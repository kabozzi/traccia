import SwiftUI

/// Collegamento al dettaglio di un movimento (usato dagli elenchi).
struct TxRoute: Hashable {
    let id: Int
}

extension View {
    /// Pagine raggiungibili da ogni scheda: movimenti filtrati e dettaglio del movimento.
    func tracciaDestinations() -> some View {
        self.navigationDestination(for: TxFilter.self) { FilteredTransactionsView(filter: $0) }
            .navigationDestination(for: TxRoute.self) { TransactionDetailView(txId: $0.id) }
            .navigationDestination(for: ManageRoute.self) { $0.view }
    }
}

/// Dettaglio di un movimento, come il pannello «Dettaglio» del sito:
/// dati della banca, categoria modificabile, nome del negozio, nota.
struct TransactionDetailView: View {
    @EnvironmentObject private var api: APIClient
    let txId: Int
    @State private var tx: Transaction?
    @State private var note = ""
    @State private var store = ""
    @State private var storeCategory: CategoryItem?
    @State private var pickingCategory = false
    @State private var pickingStoreCategory = false
    @State private var message: String?
    @State private var failure: String?
    @State private var busy = false

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 14) {
                    if let tx {
                        header(tx)
                        if let failure { ErrorBanner(message: failure) }
                        if let message {
                            Label(message, systemImage: "checkmark.circle.fill")
                                .font(.callout)
                                .foregroundStyle(Palette.ok)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        facts(tx)
                        if tx.enrich_suggestion != nil || !(tx.enrich_options ?? []).isEmpty { linkCard(tx) }
                        if tx.company != nil, tx.editable ?? true { storeCard(tx) }
                        noteCard(tx)
                        rawCard(tx)
                    } else if let failure {
                        ErrorBanner(message: failure)
                    } else {
                        ProgressView("Caricamento…").padding(.top, 40)
                    }
                }
                .padding()
            }
        }
        .navigationTitle("Movimento")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .sheet(isPresented: $pickingCategory) {
            CategoryPicker(title: "Categoria del movimento", selected: tx?.category_id) { cat in
                Task { await changeCategory(cat) }
            }
            .environmentObject(api)
        }
        .sheet(isPresented: $pickingStoreCategory) {
            CategoryPicker(title: "Categoria per questo negozio", selected: storeCategory?.id) { storeCategory = $0 }
                .environmentObject(api)
        }
    }

    private func load() async {
        guard tx == nil else { return }
        if let t = await api.fetchTransaction(id: txId) {
            apply(t)
        } else {
            failure = api.errorMessage ?? "Movimento non trovato."
        }
    }

    private func apply(_ t: Transaction) {
        tx = t
        note = t.note ?? ""
        store = t.store ?? ""
    }

    // MARK: - Sezioni

    private func header(_ tx: Transaction) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(EUR.string(cents: tx.amount_cents))
                .font(.system(size: 34, weight: .bold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(tx.amount_cents > 0 ? AnyShapeStyle(Palette.ok) : AnyShapeStyle(.primary))
            Text(tx.store ?? tx.description)
                .font(.title3.bold())
            HStack(spacing: 6) {
                Text("\(tx.account ?? "") · \(EUR.dateLabel(tx.booking_date))")
                if tx.status == "pending" { Text("· in attesa").foregroundStyle(Palette.warn) }
                if tx.needs_review { Text("· da rivedere").foregroundStyle(Palette.warn) }
            }
            .font(.footnote)
            .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func facts(_ tx: Transaction) -> some View {
        GlassCard {
            VStack(spacing: 10) {
                FactRow(label: "Data contabile", value: EUR.dateLabel(tx.booking_date))
                FactRow(label: "Data valuta", value: tx.value_date.map { EUR.dateLabel($0) } ?? "—")
                if let op = tx.operation_at, op.count >= 16 {
                    FactRow(label: "Operazione", value: "\(EUR.dateLabel(op)) alle \(op.dropFirst(11).prefix(5))")
                }
                FactRow(label: "Conto", value: tx.account ?? "—")
                FactRow(label: "Causale", value: tx.bank_category ?? "—")
                if let m = tx.merchant { FactRow(label: "Esercente", value: m) }
                if let c = tx.counterparty { FactRow(label: "Controparte", value: c) }
                if let l = tx.location { FactRow(label: "Località", value: l) }
                Divider()
                // categoria: si cambia con un tocco, come il menu del sito
                Button { pickingCategory = true } label: {
                    HStack(alignment: .firstTextBaseline) {
                        Text("Categoria").foregroundStyle(.secondary)
                        Spacer()
                        Text(tx.category ?? "Da categorizzare")
                            .multilineTextAlignment(.trailing)
                            .foregroundStyle(tx.category == nil ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.tint))
                        Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary)
                    }
                    .font(.callout)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(!(tx.editable ?? true) || busy)
                if let src = tx.category_source_label {
                    Text(src + (tx.rule_text.map { ": \($0)" } ?? ""))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                Divider()
                FactRow(label: "Tipo", value: tx.kind_label ?? tx.kind ?? "—")
                FactRow(label: "Origine", value: (tx.source_label ?? "—") + (tx.batch_file.map { " · \($0)" } ?? ""))
                if let e = tx.enrich {
                    FactRow(label: "Da \(e.provider.capitalized)",
                            value: [e.merchant, e.description].compactMap { $0 }.joined(separator: " · "))
                }
            }
        }
    }

    /// Addebito PayPal non abbinato: abbinamento possibile da confermare, oppure scelta a mano. Mai automatico.
    private func linkCard(_ tx: Transaction) -> some View {
        let provider = tx.enrich_provider ?? "PayPal"
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Pagamento \(provider)").font(.headline)
                if let s = tx.enrich_suggestion {
                    Text("Possibile abbinamento: \(s.merchant) \(EUR.string(cents: s.amount_cents)) del \(EUR.dateLabel(s.booking_date))")
                        .font(.callout)
                    Button("Conferma") { Task { await link(s.id) } }
                        .buttonStyle(.glassProminent)
                        .disabled(busy)
                }
                if let options = tx.enrich_options, !options.isEmpty {
                    Menu("Collega a un pagamento \(provider)") {
                        ForEach(options) { o in
                            Button("\(EUR.dateLabel(o.booking_date)) · \(o.merchant) · \(EUR.string(cents: o.amount_cents))") {
                                Task { await link(o.id) }
                            }
                        }
                    }
                    .disabled(busy)
                }
                Text("Non viene mai applicato da solo. Dopo il collegamento il movimento prende il nome dell'esercente; l'importo resta quello della banca.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func link(_ enrichmentId: Int) async {
        busy = true
        finish(await api.linkEnrichment(id: txId, enrichmentId: enrichmentId), ok: "Movimento abbinato al pagamento.")
    }

    private func storeCard(_ tx: Transaction) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Negozio").font(.headline)
                Text("Esercente (dalla banca): ").font(.footnote).foregroundStyle(.secondary)
                    + Text(tx.company ?? "").font(.footnote).bold()
                if let url = googleURL(tx) {
                    Link("Cerca su Google ↗", destination: url).font(.footnote)
                }
                TextField("Nome del negozio (es. Forno, Bar Centrale…)", text: $store)
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                Button { pickingStoreCategory = true } label: {
                    HStack {
                        Text("Categoria per tutti i suoi movimenti").foregroundStyle(.secondary)
                        Spacer()
                        Text(storeCategory?.label ?? "lascia com'è").multilineTextAlignment(.trailing)
                        Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary)
                    }
                    .font(.footnote)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                Button("Salva per tutti i movimenti") { Task { await saveStore() } }
                    .buttonStyle(.glassProminent)
                    .disabled(busy || store.trimmingCharacters(in: .whitespaces).isEmpty)
                Text("Vale anche per i movimenti futuri. Le categorie scelte a mano non vengono toccate.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func noteCard(_ tx: Transaction) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Nota").font(.headline)
                TextField("Aggiungi una nota (es. regalo per…, rimborsato da…)", text: $note, axis: .vertical)
                    .lineLimit(2...5)
                    .textFieldStyle(.roundedBorder)
                Button("Salva nota") { Task { await saveNote() } }
                    .buttonStyle(.glass)
                    .disabled(busy || note == (tx.note ?? ""))
            }
        }
    }

    private func rawCard(_ tx: Transaction) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 6) {
                Text("Descrizione completa della banca").font(.headline)
                Text(tx.description_raw?.isEmpty == false ? tx.description_raw! : "—")
                    .font(.system(.footnote, design: .monospaced))
                    .textSelection(.enabled)
                Text("IBAN e numeri di carta sono mascherati.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func googleURL(_ tx: Transaction) -> URL? {
        var comps = URLComponents(string: "https://www.google.com/search")
        comps?.queryItems = [URLQueryItem(name: "q", value: [tx.company, tx.location].compactMap { $0 }.joined(separator: " "))]
        return comps?.url
    }

    // MARK: - Salvataggi

    private func finish(_ result: (Transaction?, String?), ok: String) {
        busy = false
        if let t = result.0 {
            apply(t)
            failure = nil
            message = ok
        } else {
            message = nil
            failure = result.1 ?? "Operazione non riuscita."
        }
    }

    private func changeCategory(_ cat: CategoryItem) async {
        busy = true
        finish(await api.saveCategory(id: txId, categoryId: cat.id), ok: "Categoria salvata.")
    }

    private func saveNote() async {
        busy = true
        finish(await api.saveNote(id: txId, note: note), ok: note.isEmpty ? "Nota cancellata." : "Nota salvata.")
    }

    private func saveStore() async {
        busy = true
        finish(await api.saveStore(id: txId, store: store, categoryId: storeCategory?.id),
               ok: "Nome salvato per tutti i movimenti di questo esercente.")
        storeCategory = nil
    }
}

private struct FactRow: View {
    let label: String
    let value: String

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(label).foregroundStyle(.secondary)
            Spacer(minLength: 12)
            Text(value).multilineTextAlignment(.trailing)
        }
        .font(.callout)
    }
}

/// Scelta della categoria con ricerca (solo sottocategorie, come nel menu del sito).
struct CategoryPicker: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    let title: String
    let selected: Int?
    let onPick: (CategoryItem) -> Void
    @State private var search = ""

    private var groups: [(String, [CategoryItem])] {
        let needle = search.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: nil)
        let leaves = api.categories.filter { !($0.is_parent ?? false) }
            .filter { needle.isEmpty || $0.label.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: nil).contains(needle) }
        var order: [String] = []
        var map: [String: [CategoryItem]] = [:]
        for c in leaves {
            if map[c.group] == nil { order.append(c.group) }
            map[c.group, default: []].append(c)
        }
        return order.map { ($0, map[$0] ?? []) }
    }

    var body: some View {
        NavigationStack {
            List {
                ForEach(groups, id: \.0) { group, items in
                    Section(group) {
                        ForEach(items) { c in
                            Button {
                                onPick(c)
                                dismiss()
                            } label: {
                                HStack {
                                    Text(c.label.components(separatedBy: " › ").last ?? c.label)
                                        .foregroundStyle(.primary)
                                    Spacer()
                                    if c.id == selected { Image(systemName: "checkmark").foregroundStyle(.tint) }
                                }
                            }
                        }
                    }
                }
            }
            .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always), prompt: "Cerca categoria")
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annulla") { dismiss() } }
            }
            .task { if api.categories.isEmpty { await api.refreshCategories() } }
        }
    }
}
