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

struct ReviewGroup: Decodable, Identifiable {
    var id: String { key + "|" + (dir ?? "") }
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
}

struct ReviewResponse: Decodable {
    let account_id: Int?
    let total: Int
    let offset: Int
    let has_more: Bool
    let tx_total: Int
    let no_key: Int
    let confident: Int
    let confident_threshold: Double
    let groups: [ReviewGroup]
}

/// Da rivedere: una scheda per esercente (decidi una volta, vale per tutti i suoi movimenti) oppure per movimento.
struct ReviewView: View {
    @EnvironmentObject private var api: APIClient
    @State private var mode = 0
    @State private var data: ReviewResponse?
    @State private var groups: [ReviewGroup] = []
    @State private var message: String?
    @State private var failure: String?
    @State private var askConfirmAll = false

    var body: some View {
        VStack(spacing: 0) {
            Picker("Vista", selection: $mode) {
                Text("Per esercente\(data.map { " (\($0.total) schede)" } ?? "")").tag(0)
                Text("Per movimento\(data.map { " (\($0.tx_total))" } ?? "")").tag(1)
            }
            .pickerStyle(.segmented)
            .padding([.horizontal, .top])
            .padding(.bottom, 8)
            if mode == 0 {
                merchants
            } else {
                FilteredTransactionsView(filter: TxFilter(title: "Da rivedere", month: nil, accountId: data?.account_id,
                                                          reviewOnly: true), embedded: true)
            }
        }
        .background(TracciaBackground())
        .navigationTitle("Da rivedere")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load(reset: true) }
        .confirmationDialog("Confermare tutte le \(data?.confident ?? 0) proposte più sicure?", isPresented: $askConfirmAll,
                            titleVisibility: .visible) {
            Button("Conferma tutte") { Task { await confirmAll() } }
            Button("Annulla", role: .cancel) {}
        } message: {
            Text("Le categorie verranno applicate a tutti i movimenti di quegli esercenti.")
        }
    }

    private var merchants: some View {
        ScrollView {
            LazyVStack(spacing: 14) {
                Text("Una scheda per esercente: decidi una volta e vale per tutti i suoi movimenti, anche i prossimi. Le categorie scelte a mano su un singolo movimento non vengono toccate.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if let message {
                    Label(message, systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(Palette.ok)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                if let failure { ErrorBanner(message: failure) }
                if let d = data, d.confident > 0 {
                    GlassCard {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("\(d.confident) \(d.confident == 1 ? "proposta" : "proposte") con confidenza almeno \(String(format: "%.1f", d.confident_threshold).replacingOccurrences(of: ".", with: ","))")
                            Button("Conferma tutte quelle sopra 0,9") { askConfirmAll = true }
                                .buttonStyle(.glassProminent)
                        }
                    }
                }
                if data != nil, groups.isEmpty {
                    GlassCard { Text("Nessun esercente da rivedere. 🎉") }
                }
                ForEach(groups) { g in
                    ReviewCard(group: g, accountId: data?.account_id) { msg, err in
                        message = msg
                        failure = err
                        if err == nil { Task { await load(reset: true) } }
                    }
                }
                if data?.has_more == true {
                    Button("Altri esercenti") { Task { await load(reset: false) } }
                        .buttonStyle(.glass)
                }
                if data == nil, failure == nil { ProgressView("Caricamento…").padding(.top, 30) }
            }
            .padding()
            .padding(.bottom, 96)      // spazio sotto l'ultima scheda: la barra in basso non copre i suoi collegamenti
        }
        .refreshable { await load(reset: true) }
    }

    private func load(reset: Bool) async {
        let offset = reset ? 0 : groups.count
        let (res, err) = await api.get(ReviewResponse.self, "/api/v1/review",
                                       [URLQueryItem(name: "offset", value: "\(offset)")], withAccount: true)
        if let res {
            data = res
            groups = reset ? res.groups : groups + res.groups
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
}

/// Scheda di un esercente: descrizione originale, proposta (se c'è), Conferma / Cambia categoria.
private struct ReviewCard: View {
    @EnvironmentObject private var api: APIClient
    let group: ReviewGroup
    let accountId: Int?
    let done: (String?, String?) -> Void
    @State private var category: CategoryItem?
    @State private var brand = ""
    @State private var picking = false
    @State private var busy = false

    private var isMixed: Bool { group.mixed == true }
    private var dirLabel: String { group.dir == "in" ? "entrate" : "uscite" }
    private var isPerson: Bool { group.op_kind == "bonifico_in" || group.op_kind == "bonifico_out" }
    private var kindLabel: String? {
        ["carta": "pagamento con carta", "sdd": "addebito diretto", "bonifico_in": "bonifico ricevuto",
         "bonifico_out": "bonifico inviato"][group.op_kind ?? ""]
    }

    var body: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text(group.has_proposal ? (group.brand ?? group.key) : group.key).font(.headline)
                Text(meta).font(.caption).foregroundStyle(.secondary)
                Text("\(isPerson ? "Controparte" : "Esercente") (dalla banca): ").font(.footnote).foregroundStyle(.secondary)
                    + Text(group.key).font(.footnote).bold()
                Text(group.sample).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary).lineLimit(3)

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
                        if let a = group.activity { Text(a).font(.footnote) }
                        if let c = group.proposal_category {
                            Text("→ \(c)").font(.footnote.bold())
                        } else {
                            Text("categoria proposta non valida\(group.ai_category.map { ": «\($0)»" } ?? "")")
                                .font(.footnote).foregroundStyle(Palette.warn)
                        }
                        if let r = group.reason { Text(r).font(.caption).foregroundStyle(.secondary) }
                        if !group.sources.isEmpty {
                            HStack(spacing: 8) {
                                Text("Fonti:").font(.caption).foregroundStyle(.secondary)
                                ForEach(Array(group.sources.enumerated()), id: \.offset) { i, u in
                                    if let url = URL(string: u) { Link("\(i + 1)", destination: url).font(.caption) }
                                }
                            }
                        }
                    }
                    .padding(.leading, 10)
                    .overlay(alignment: .leading) { Rectangle().fill(.tint).frame(width: 3) }
                    if group.proposal_category_id != nil {
                        Button("Conferma") { Task { await confirm() } }
                            .buttonStyle(.glassProminent)
                            .disabled(busy)
                    }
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
                    if !isPerson, let url = googleURL { Link("Cerca su Google ↗", destination: url) }
                    NavigationLink("Vedi i movimenti",
                                   value: TxFilter(title: group.key, month: nil, direction: group.dir, accountId: accountId, query: group.key, reviewOnly: true))
                }
                .font(.footnote)
            }
        }
        .onAppear { brand = group.brand ?? "" }
        .sheet(isPresented: $picking) {
            CategoryPicker(title: "Categoria per \(group.key)", selected: category?.id ?? group.proposal_category_id) { category = $0 }
                .environmentObject(api)
        }
    }

    private var meta: String {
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
}
