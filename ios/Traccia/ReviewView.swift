import SwiftUI

/// Sezioni di gestione raggiungibili dalle impostazioni e dalla Panoramica.
enum ManageRoute: String, Hashable, CaseIterable {
    case review, budgetSet, recurring, bank, categories, rules, importFile, aiUsage

    var title: String {
        switch self {
        case .review: return "Da rivedere"
        case .budgetSet: return "Imposta budget"
        case .recurring: return "Ricorrenze"
        case .bank: return "Banca"
        case .categories: return "Categorie"
        case .rules: return "Regole"
        case .importFile: return "Importa da Excel"
        case .aiUsage: return "Uso AI"
        }
    }

    var icon: String {
        switch self {
        case .review: return "checklist"
        case .budgetSet: return "slider.horizontal.3"
        case .recurring: return "repeat"
        case .bank: return "building.columns"
        case .categories: return "square.grid.2x2"
        case .rules: return "list.bullet.rectangle"
        case .importFile: return "square.and.arrow.down"
        case .aiUsage: return "chart.bar.fill"
        }
    }

    @ViewBuilder var view: some View {
        switch self {
        case .review: ReviewView()
        case .budgetSet: BudgetSettingsView()
        case .recurring: RecurringView()
        case .bank: BankView()
        case .categories: CategoriesView()
        case .rules: RulesView()
        case .importFile: ImportView()
        case .aiUsage: AIUsageView()
        }
    }
}

struct SimpleResult: Decodable {
    let ok: Bool
    let message: String?
}

struct ReviewMatch: Decodable {
    let id: Int
    let merchant: String
    let amount_cents: Int
    let booking_date: String
}

/// Movimenti da rivedere divisi nelle due sezioni (confirm + categorize = total).
struct ReviewCounts: Decodable {
    let confirm: Int
    let categorize: Int
    let total: Int
}

/// Ultima conferma multipla ancora annullabile.
struct ReviewUndo: Decodable {
    let id: Int
    let merchants: Int
    let movements: Int
    let seconds_left: Int
}

struct ReviewGroup: Decodable, Identifiable {
    var id: String { [kind ?? "", key, dir ?? "", tx_id.map { String($0) } ?? ""].joined(separator: "|") }
    let key: String
    /// Verso dei movimenti della scheda: "out" (uscite) o "in" (entrate). Assente sui server più vecchi.
    let dir: String?
    /// L'esercente ha sia uscite sia entrate: la scelta vale solo per i movimenti di questa scheda.
    let mixed: Bool?
    let count: Int
    let total_cents: Int
    let first: String
    let last: String
    let city: String?
    let op_kind: String?
    let sample: String
    let brand: String?
    let activity: String?
    let has_proposal: Bool
    let proposal_category_id: Int?
    let proposal_category: String?
    let confidence: Double?
    let reason: String?
    let grounded: Bool
    let ai_category: String?
    let sources: [String]
    /// "rule" proposta per l'esercente, "tx" categoria proposta su un movimento, "match" possibile abbinamento, "none".
    let kind: String?
    /// Proposta con una categoria valida: si può confermare insieme ad altre.
    let selectable: Bool?
    let tx_id: Int?
    let account: String?
    let match: ReviewMatch?

    var canSelect: Bool { selectable == true }
    /// Voce da mandare alla conferma multipla.
    var item: [String: Any] {
        kind == "tx" ? ["kind": "tx", "tx_id": tx_id ?? 0] : ["kind": "rule", "key": key, "dir": dir ?? ""]
    }
}

struct ReviewResponse: Decodable {
    let account_id: Int?
    let section: String?
    let counts: ReviewCounts?
    let total: Int
    let offset: Int
    let has_more: Bool
    let tx_total: Int
    let no_key: Int
    let confident: Int
    let confident_threshold: Double
    let undo: ReviewUndo?
    let groups: [ReviewGroup]
}

struct BulkConfirmResult: Decodable {
    let ok: Bool
    let message: String?
    let undo: ReviewUndo?
}

/// Da rivedere, in due sezioni: «Da confermare» (c'è già una proposta: basta approvarla, anche più insieme) e
/// «Da categorizzare» (la categoria va scelta a mano). Dentro ogni sezione: per esercente oppure per movimento.
struct ReviewView: View {
    @EnvironmentObject private var api: APIClient
    @State private var section: String?          // nil = la sceglie il server: «confirm» se ha elementi
    @State private var mode = 0
    @State private var data: ReviewResponse?
    @State private var groups: [ReviewGroup] = []
    @State private var message: String?
    @State private var failure: String?
    @State private var askConfirmAll = false
    @State private var editMode: EditMode = .inactive
    @State private var selected = Set<String>()
    @State private var askConfirmSelected = false
    @State private var undo: ReviewUndo?
    @State private var busy = false
    @State private var pushFilter: TxFilter?
    @State private var pushTx: TxRoute?

    private var current: String { section ?? data?.section ?? "confirm" }
    private var selecting: Bool { editMode.isEditing }
    /// Schede che si possono selezionare: solo quelle caricate nella sezione e nel conto correnti, con categoria valida.
    private var selectable: [ReviewGroup] { current == "confirm" && mode == 0 ? groups.filter(\.canSelect) : [] }
    private var chosen: [ReviewGroup] { selectable.filter { selected.contains($0.id) } }

    var body: some View {
        VStack(spacing: 0) {
            Picker("Sezione", selection: Binding(get: { current }, set: { new in
                section = new
                endSelection()
                Task { await load(reset: true) }
            })) {
                Text("Da confermare\(data?.counts.map { " (\($0.confirm))" } ?? "")").tag("confirm")
                Text("Da categorizzare\(data?.counts.map { " (\($0.categorize))" } ?? "")").tag("categorize")
            }
            .pickerStyle(.segmented)
            .padding([.horizontal, .top])
            .disabled(selecting)
            Picker("Vista", selection: $mode) {
                Text("Per esercente\(data.map { " (\($0.total) schede)" } ?? "")").tag(0)
                Text("Per movimento\(data.map { " (\($0.tx_total))" } ?? "")").tag(1)
            }
            .pickerStyle(.segmented)
            .padding(.horizontal)
            .padding(.vertical, 8)
            .disabled(selecting)
            if mode == 0 {
                merchants
            } else {
                FilteredTransactionsView(filter: TxFilter(title: "Da rivedere", month: nil, accountId: data?.account_id,
                                                          reviewOnly: true, reviewSection: current), embedded: true)
                    .id(current)
            }
        }
        .background(TracciaBackground())
        .navigationTitle("Da rivedere")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if !selectable.isEmpty {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(selecting ? "Fine" : "Seleziona") {
                        withAnimation { if selecting { endSelection() } else { editMode = .active } }
                    }
                }
            }
        }
        .navigationDestination(item: $pushFilter) { FilteredTransactionsView(filter: $0) }
        .navigationDestination(item: $pushTx) { TransactionDetailView(txId: $0.id) }
        .task { await load(reset: true) }
        .confirmationDialog("Confermare tutte le \(data?.confident ?? 0) proposte più sicure?", isPresented: $askConfirmAll,
                            titleVisibility: .visible) {
            Button("Conferma tutte") { Task { await confirmAll() } }
            Button("Annulla", role: .cancel) {}
        } message: {
            Text("Le categorie verranno applicate a tutti i movimenti di quegli esercenti.")
        }
        .confirmationDialog(chosen.count == 1 ? "Confermare la proposta selezionata?" : "Confermare le \(chosen.count) proposte selezionate?",
                            isPresented: $askConfirmSelected, titleVisibility: .visible) {
            Button("Conferma selezionati") { Task { await confirmSelected() } }
            Button("Annulla", role: .cancel) {}
        } message: {
            Text(selectionSummary)
        }
    }

    private var selectionSummary: String {
        let n = chosen.count, m = chosen.reduce(0) { $0 + $1.count }
        return "\(n == 1 ? "1 esercente" : "\(n) esercenti"), \(m == 1 ? "1 movimento" : "\(m) movimenti") da categorizzare. "
            + "Potrai annullare per qualche minuto."
    }

    private var merchants: some View {
        List(selection: $selected) {
            Group {
                if !selecting {
                    Text(current == "confirm"
                         ? "Qui c'è già una proposta: basta confermarla o cambiarla. Confermando un esercente la categoria vale per tutti i suoi movimenti, anche i prossimi."
                         : "Qui non c'è nessuna proposta: la categoria la scegli tu. Decidi una volta per esercente e vale per tutti i suoi movimenti, anche i prossimi.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    Text("Tocca le schede da confermare. Si possono scegliere solo le proposte con una categoria valida.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                if let message {
                    Label(message, systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(Palette.ok)
                }
                if let failure { ErrorBanner(message: failure) }
                if let u = undo, !selecting {
                    GlassCard {
                        HStack {
                            Text("Ultima conferma multipla: \(u.merchants) \(u.merchants == 1 ? "proposta" : "proposte"), \(u.movements) \(u.movements == 1 ? "movimento" : "movimenti").")
                                .font(.callout)
                            Spacer()
                            Button("Annulla") { Task { await undoLast() } }
                                .buttonStyle(.glass)
                                .disabled(busy)
                        }
                    }
                }
                if let d = data, d.confident > 0, !selecting {
                    GlassCard {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("\(d.confident) \(d.confident == 1 ? "proposta" : "proposte") con confidenza almeno \(String(format: "%.1f", d.confident_threshold).replacingOccurrences(of: ".", with: ","))")
                            Button("Conferma tutte quelle sopra 0,9") { askConfirmAll = true }
                                .buttonStyle(.glassProminent)
                        }
                    }
                }
                if data != nil, groups.isEmpty {
                    GlassCard { Text(current == "confirm" ? "Nessuna proposta da confermare. 🎉" : "Nessun esercente da categorizzare. 🎉") }
                }
            }
            .selectionDisabled()
            .listRowBackground(Color.clear)
            .listRowSeparator(.hidden)
            .listRowInsets(EdgeInsets(top: 6, leading: 16, bottom: 6, trailing: 16))

            ForEach(groups) { g in
                ReviewCard(group: g, accountId: data?.account_id, editing: selecting,
                           openFilter: { pushFilter = $0 }, openTx: { pushTx = $0 }) { msg, err in
                    message = msg
                    failure = err
                    if err == nil { Task { await load(reset: true) } }
                }
                .selectionDisabled(!g.canSelect)
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
                .listRowInsets(EdgeInsets(top: 7, leading: 16, bottom: 7, trailing: 16))
            }

            Group {
                if data?.has_more == true {
                    Button("Altre schede") { Task { await load(reset: false) } }
                        .buttonStyle(.glass)
                }
                if data == nil, failure == nil { ProgressView("Caricamento…").frame(maxWidth: .infinity).padding(.top, 30) }
            }
            .selectionDisabled()
            .listRowBackground(Color.clear)
            .listRowSeparator(.hidden)
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .environment(\.editMode, $editMode)
        // spazio sotto l'ultima scheda: né la barra delle sezioni né quella della selezione coprono i suoi collegamenti
        .contentMargins(.bottom, selecting ? 16 : 96, for: .scrollContent)
        .safeAreaInset(edge: .bottom) { if selecting { selectionBar } }
        .refreshable { await load(reset: true) }
    }

    /// Barra in basso della selezione multipla: sta sopra la barra delle sezioni e l'elenco le lascia spazio.
    private var selectionBar: some View {
        VStack(spacing: 10) {
            HStack(spacing: 10) {
                Button("Seleziona tutti") { selected = Set(selectable.map(\.id)) }
                    .disabled(chosen.count == selectable.count)
                Spacer()
                Button("Deseleziona tutti") { selected.removeAll() }
                    .disabled(chosen.isEmpty)
            }
            .font(.callout)
            Button {
                askConfirmSelected = true
            } label: {
                Text("Conferma selezionati (\(chosen.count))").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glassProminent)
            .disabled(chosen.isEmpty || busy)
        }
        .padding(14)
        .glassEffect(.regular, in: .rect(cornerRadius: 24))
        .padding(.horizontal)
        .padding(.bottom, 8)
    }

    private func endSelection() {
        editMode = .inactive
        selected.removeAll()
    }

    private func load(reset: Bool) async {
        let offset = reset ? 0 : groups.count
        var items = [URLQueryItem(name: "offset", value: "\(offset)")]
        if let section { items.append(URLQueryItem(name: "section", value: section)) }
        let (res, err) = await api.get(ReviewResponse.self, "/api/v1/review", items, withAccount: true)
        if let res {
            data = res
            groups = reset ? res.groups : groups + res.groups
            undo = res.undo
            selected = selected.intersection(Set(groups.filter(\.canSelect).map(\.id)))
            if groups.filter(\.canSelect).isEmpty { editMode = .inactive }
            failure = nil
        } else {
            failure = err
        }
    }

    private func confirmAll() async {
        let (res, err) = await api.post(SimpleResult.self, "/api/v1/review/confirm-confident")
        message = res?.message
        failure = err
        await load(reset: true)
        await api.refreshAll()
    }

    private func confirmSelected() async {
        let items = chosen.map(\.item)
        guard !items.isEmpty else { return }
        busy = true
        let (res, err) = await api.post(BulkConfirmResult.self, "/api/v1/review/confirm-many", ["items": items], withAccount: true)
        busy = false
        message = res?.message
        failure = err
        if res != nil { endSelection() }
        await load(reset: true)
        await api.refreshAll()
    }

    private func undoLast() async {
        busy = true
        let (res, err) = await api.post(SimpleResult.self, "/api/v1/review/undo")
        busy = false
        message = res?.message
        failure = err
        await load(reset: true)
        await api.refreshAll()
    }
}

/// Scheda di un esercente (o di un movimento con una proposta): descrizione originale, proposta in evidenza,
/// Conferma / Cambia categoria. Durante la selezione multipla mostra solo il riepilogo.
private struct ReviewCard: View {
    @EnvironmentObject private var api: APIClient
    let group: ReviewGroup
    let accountId: Int?
    let editing: Bool
    let openFilter: (TxFilter) -> Void
    let openTx: (TxRoute) -> Void
    let done: (String?, String?) -> Void
    @State private var category: CategoryItem?
    @State private var brand = ""
    @State private var picking = false
    @State private var busy = false

    private var isMixed: Bool { group.mixed == true }
    private var isMovement: Bool { group.kind == "tx" || group.kind == "match" }
    private var dirLabel: String { group.dir == "in" ? "entrate" : "uscite" }
    private var isPerson: Bool { group.op_kind == "bonifico_in" || group.op_kind == "bonifico_out" }
    private var kindLabel: String? {
        ["carta": "pagamento con carta", "sdd": "addebito diretto", "bonifico_in": "bonifico ricevuto",
         "bonifico_out": "bonifico inviato"][group.op_kind ?? ""]
    }

    var body: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text(group.has_proposal && !isMovement ? (group.brand ?? group.key) : group.key).font(.headline)
                Text(meta).font(.caption).foregroundStyle(.secondary)
                if !isMovement {
                    Text("\(isPerson ? "Controparte" : "Esercente") (dalla banca): ").font(.footnote).foregroundStyle(.secondary)
                        + Text(group.key).font(.footnote).bold()
                }
                if !editing {
                    Text(group.sample).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary).lineLimit(3)
                }
                if isMovement { movementProposal } else { merchantProposal }
                if !editing {
                    if isMovement { movementActions } else { merchantActions }
                }
            }
        }
        .onAppear { brand = group.brand ?? "" }
        .sheet(isPresented: $picking) {
            CategoryPicker(title: "Categoria per \(group.key)", selected: category?.id ?? group.proposal_category_id) { category = $0 }
                .environmentObject(api)
        }
    }

    // MARK: proposta in evidenza

    @ViewBuilder private var merchantProposal: some View {
        if group.has_proposal {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text("\(Int(((group.confidence ?? 0) * 100).rounded()))%")
                        .font(.caption.bold())
                        .padding(.horizontal, 7).padding(.vertical, 2)
                        .foregroundStyle((group.confidence ?? 0) >= 0.7 ? Palette.ok : Palette.warn)
                        .background(((group.confidence ?? 0) >= 0.7 ? Palette.ok : Palette.warn).opacity(0.15), in: .capsule)
                    Text("Proposta\(group.grounded ? " con ricerca web" : ""): ").font(.footnote)
                        + Text(group.brand ?? group.key).font(.footnote).bold()
                }
                if let a = group.activity, !editing { Text(a).font(.footnote) }
                if let c = group.proposal_category {
                    Text("→ \(c)").font(.callout.bold())
                } else {
                    Text("categoria proposta non valida\(group.ai_category.map { ": «\($0)»" } ?? "")")
                        .font(.footnote).foregroundStyle(Palette.warn)
                }
                if !editing {
                    if let r = group.reason { Text(r).font(.caption).foregroundStyle(.secondary) }
                    if !group.sources.isEmpty {
                        HStack(spacing: 8) {
                            Text("Fonti:").font(.caption).foregroundStyle(.secondary)
                            ForEach(Array(group.sources.enumerated()), id: \.offset) { i, u in
                                if let url = URL(string: u) { Link("\(i + 1)", destination: url).font(.caption).buttonStyle(.borderless) }
                            }
                        }
                    }
                }
            }
            .padding(.leading, 10)
            .overlay(alignment: .leading) { Rectangle().fill(.tint).frame(width: 3) }
        }
    }

    @ViewBuilder private var movementProposal: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let m = group.match {
                Text("Possibile abbinamento a un pagamento PayPal").font(.footnote)
                Text("→ \(m.merchant) · \(EUR.string(cents: m.amount_cents)) · \(EUR.dateLabel(m.booking_date))").font(.callout.bold())
                if !editing {
                    Text("Confermando, il movimento prende il nome dell'esercente; la categoria la scegli dopo.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } else {
                Text("Categoria proposta").font(.footnote)
                Text("→ \(group.proposal_category ?? "—")").font(.callout.bold())
            }
        }
        .padding(.leading, 10)
        .overlay(alignment: .leading) { Rectangle().fill(.tint).frame(width: 3) }
    }

    // MARK: azioni

    @ViewBuilder private var merchantActions: some View {
        if group.has_proposal, group.proposal_category_id != nil {
            Button("Conferma") { Task { await confirm() } }
                .buttonStyle(.glassProminent)
                .disabled(busy)
        }
        Button { picking = true } label: {
            HStack {
                Text(group.has_proposal ? "Cambia categoria" : "Categoria").foregroundStyle(.secondary)
                Spacer()
                Text(category?.label ?? group.proposal_category ?? "scegli").multilineTextAlignment(.trailing)
                Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary)
            }
            .font(.callout)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        TextField(isPerson ? "Nome da mostrare (facoltativo)" : "Nome del negozio (facoltativo)", text: $brand)
            .textFieldStyle(.roundedBorder)
            .autocorrectionDisabled()
        Button(isMixed ? "Salva per queste \(dirLabel)" : "Salva per tutti i movimenti") { Task { await save() } }
            .buttonStyle(.glass)
            .disabled(busy || category == nil)
        HStack(spacing: 14) {
            if !isPerson, let url = googleURL { Link("Cerca su Google ↗", destination: url).buttonStyle(.borderless) }
            Button("Vedi i movimenti") {
                openFilter(TxFilter(title: group.key, month: nil, direction: group.dir, accountId: accountId,
                                    query: group.key, reviewOnly: true))
            }
            .buttonStyle(.borderless)
        }
        .font(.footnote)
    }

    @ViewBuilder private var movementActions: some View {
        Button(group.match != nil ? "Conferma abbinamento" : "Conferma") { Task { await confirmMovement() } }
            .buttonStyle(.glassProminent)
            .disabled(busy)
        Button(group.match != nil ? "Apri il movimento" : "Cambia categoria") {
            if let id = group.tx_id { openTx(TxRoute(id: id)) }
        }
        .buttonStyle(.borderless)
        .font(.footnote)
    }

    private var meta: String {
        if isMovement {
            return [EUR.string(cents: group.total_cents), EUR.dateLabel(group.first), group.account, kindLabel]
                .compactMap { $0 }.joined(separator: " · ")
        }
        var parts = ["\(group.count) \(group.count == 1 ? "movimento" : "movimenti")", EUR.string(cents: group.total_cents),
                     group.first == group.last ? EUR.dateLabel(group.first) : "\(EUR.dateLabel(group.first)) – \(EUR.dateLabel(group.last))"]
        if let c = group.city { parts.append(c) }
        if let k = kindLabel { parts.append(k) }
        if isMixed { parts.append(dirLabel) }
        return parts.joined(separator: " · ")
    }

    private var googleURL: URL? {
        var comps = URLComponents(string: "https://www.google.com/search")
        comps?.queryItems = [URLQueryItem(name: "q", value: [group.key, group.city].compactMap { $0 }.joined(separator: " "))]
        return comps?.url
    }

    private func save() async {
        guard let category else { return }
        busy = true
        let (res, err) = await api.post(SimpleResult.self, "/api/v1/review/merchant",
                                        ["key": group.key, "category_id": category.id, "brand": brand, "dir": group.dir ?? ""])
        busy = false
        if res != nil { await api.refreshAll() }
        done(res?.message, err)
    }

    private func confirm() async {
        busy = true
        let (res, err) = await api.post(SimpleResult.self, "/api/v1/review/confirm", ["key": group.key, "dir": group.dir ?? ""])
        busy = false
        if res != nil { await api.refreshAll() }
        done(res?.message, err)
    }

    /// Scheda di un singolo movimento: conferma la categoria proposta oppure l'abbinamento al pagamento PayPal.
    private func confirmMovement() async {
        guard let id = group.tx_id else { return }
        busy = true
        var ok = false
        var err: String?
        if let m = group.match {
            let (tx, e) = await api.linkEnrichment(id: id, enrichmentId: m.id)
            ok = tx != nil
            err = e
        } else if let cat = group.proposal_category_id {
            let (tx, e) = await api.saveCategory(id: id, categoryId: cat)
            ok = tx != nil
            err = e
        }
        busy = false
        if ok { await api.refreshAll() }
        done(ok ? (group.match != nil ? "Movimento abbinato al pagamento." : "Categoria confermata.") : nil, err)
    }
}
