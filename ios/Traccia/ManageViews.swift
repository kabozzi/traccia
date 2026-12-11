import Charts
import SwiftUI
import UniformTypeIdentifiers

// Sezioni di gestione: le stesse pagine del sito (Imposta budget, Ricorrenze, Categorie, Regole, Importa da Excel),
// con le stesse funzioni lato server (src/budget/web/api_v1_manage.py).

/// Riga di esito in cima alle schermate di gestione.
private struct Outcome: View {
    let message: String?
    let failure: String?

    var body: some View {
        if let failure { ErrorBanner(message: failure) }
        if let message {
            Label(message, systemImage: "checkmark.circle.fill")
                .font(.callout)
                .foregroundStyle(Palette.ok)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

// MARK: - Imposta budget

struct BudgetSettingRow: Decodable, Identifiable {
    var id: Int { category_id }
    let category_id: Int
    let name: String
    let parent: String?
    let is_parent: Bool
    let limit_cents: Int?
    let spent_cents: Int?
}

struct BudgetSettingsResponse: Decodable {
    let month: String
    let account_id: Int?
    let rows: [BudgetSettingRow]
}

struct BudgetSettingsView: View {
    @EnvironmentObject private var api: APIClient
    @State private var data: BudgetSettingsResponse?
    @State private var month: String?
    @State private var message: String?
    @State private var failure: String?

    var body: some View {
        Form {
            Section {
                HStack {
                    Button { shift(-1) } label: { Image(systemName: "chevron.left") }.buttonStyle(.borderless)
                    Spacer()
                    Text("da \(EUR.monthLabel(data?.month ?? ""))").font(.headline)
                    Spacer()
                    Button { shift(1) } label: { Image(systemName: "chevron.right") }.buttonStyle(.borderless)
                }
                Outcome(message: message, failure: failure)
            } footer: {
                Text("Scrivi l'importo mensile accanto alla categoria e premi Invio. Vale da questo mese in poi; vuoto = nessun budget. Sulla categoria principale conta tutta la spesa delle sue sottocategorie.")
            }
            if let d = data {
                ForEach(d.rows.filter(\.is_parent)) { parent in
                    Section(parent.name) {
                        BudgetField(row: parent, label: "Tutta la categoria", month: d.month) { m, f in finish(m, f) }
                        ForEach(d.rows.filter { $0.parent == parent.name }) { child in
                            BudgetField(row: child, label: child.name, month: d.month) { m, f in finish(m, f) }
                        }
                    }
                }
            } else if failure == nil {
                ProgressView("Caricamento…")
            }
        }
        .navigationTitle("Imposta budget")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func load() async {
        let items = month.map { [URLQueryItem(name: "month", value: $0)] } ?? []
        let (res, err) = await api.get(BudgetSettingsResponse.self, "/api/v1/budgets/settings", items, withAccount: true)
        if let res { data = res }
        if let err { failure = err }
    }

    private func shift(_ delta: Int) {
        let parts = (data?.month ?? "").split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2 else { return }
        let idx = parts[0] * 12 + (parts[1] - 1) + delta
        month = String(format: "%04d-%02d", idx / 12, idx % 12 + 1)
        message = nil
        Task { await load() }
    }

    private func finish(_ msg: String?, _ err: String?) {
        message = msg
        failure = err
        Task {
            await load()
            await api.refreshBudgets(month: api.budgets?.month)
        }
    }
}

private struct BudgetField: View {
    @EnvironmentObject private var api: APIClient
    let row: BudgetSettingRow
    let label: String
    let month: String
    let done: (String?, String?) -> Void
    @State private var text = ""

    private var current: String { row.limit_cents.map { EUR.plain(cents: $0) } ?? "" }

    var body: some View {
        HStack {
            Text(label)
            Spacer()
            TextField("—", text: $text)
                .keyboardType(.numbersAndPunctuation)
                .multilineTextAlignment(.trailing)
                .frame(width: 96)
                .onSubmit { Task { await save() } }
            Text("€").foregroundStyle(.secondary)
            if text != current {
                Button("Salva") { Task { await save() } }.buttonStyle(.borderless)
            }
        }
        .onAppear { text = current }
        .onChange(of: row.limit_cents) { text = current }
    }

    private func save() async {
        let (res, err) = await api.post(SimpleResult.self, "/api/v1/budgets",
                                        ["category_id": row.category_id, "amount": text, "valid_from": month])
        done(res?.message, err)
    }
}

// MARK: - Ricorrenze

struct RecurringRow: Decodable, Identifiable {
    struct Past: Decodable {
        let date: String
        let amount_cents: Int
    }
    let id: Int
    let name: String
    let account: String
    let status: String
    let cadence: String
    let category: String?
    let last_date: String?
    let next_due: String?
    let amount_cents: Int
    let occurrences: Int
    let note: String?
    let history: [Past]
}

struct RecurringResponse: Decodable {
    struct Upcoming: Decodable {
        let due: String
        let name: String
        let confirmed: Bool
        let amount_cents: Int
    }
    let ok: Bool?
    let message: String?
    let rows: [RecurringRow]
    let upcoming: [Upcoming]
}

struct RecurringView: View {
    @EnvironmentObject private var api: APIClient
    @State private var data: RecurringResponse?
    @State private var message: String?
    @State private var failure: String?
    @State private var busy = false

    var body: some View {
        List {
            Section {
                Outcome(message: message, failure: failure)
                Button {
                    Task { await run("/api/v1/recurring/refresh", [:]) }
                } label: {
                    HStack { Text("Cerca ricorrenze nei movimenti"); if busy { Spacer(); ProgressView() } }
                }
                .disabled(busy)
            }
            if let d = data {
                if !d.upcoming.isEmpty {
                    Section("In arrivo entro fine mese") {
                        ForEach(Array(d.upcoming.enumerated()), id: \.offset) { _, u in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(u.name)
                                    Text("\(EUR.dateLabel(u.due)) · \(u.confirmed ? "confermata" : "proposta")")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                AmountText(cents: u.amount_cents)
                            }
                        }
                    }
                }
                ForEach([("proposed", "Da confermare"), ("confirmed", "Confermate"), ("ignored", "Ignorate")], id: \.0) { status, title in
                    let rows = d.rows.filter { $0.status == status }
                    if !rows.isEmpty {
                        Section("\(title) (\(rows.count))") {
                            ForEach(rows) { r in row(r) }
                        }
                    }
                }
                if d.rows.isEmpty {
                    Text("Nessuna ricorrenza trovata per questo conto.").foregroundStyle(.secondary)
                }
            } else if failure == nil {
                ProgressView("Caricamento…")
            }
        }
        .navigationTitle("Ricorrenze")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    private func row(_ r: RecurringRow) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(r.name).font(.callout.weight(.medium))
                Spacer()
                AmountText(cents: r.amount_cents)
            }
            Text([r.cadence, r.account, r.category].compactMap { $0 }.joined(separator: " · "))
                .font(.caption).foregroundStyle(.secondary)
            Text("ultima \(r.last_date.map { EUR.dateLabel($0) } ?? "—") · prossima \(r.next_due.map { EUR.dateLabel($0) } ?? "—")")
                .font(.caption).foregroundStyle(.secondary)
            if let n = r.note, !n.isEmpty { Text(n).font(.caption).foregroundStyle(.secondary) }
            HStack(spacing: 10) {
                if r.status != "confirmed" {
                    Button("Conferma") { Task { await run("/api/v1/recurring/\(r.id)", ["status": "confirmed"]) } }
                        .buttonStyle(.borderedProminent)
                }
                if r.status != "ignored" {
                    Button("Ignora") { Task { await run("/api/v1/recurring/\(r.id)", ["status": "ignored"]) } }
                        .buttonStyle(.bordered)
                }
                if r.status == "ignored" || r.status == "confirmed" {
                    Button("Torna a proposta") { Task { await run("/api/v1/recurring/\(r.id)", ["status": "proposed"]) } }
                        .buttonStyle(.bordered)
                }
            }
            .controlSize(.small)
            .disabled(busy)
        }
        .padding(.vertical, 2)
    }

    private func load() async {
        let (res, err) = await api.get(RecurringResponse.self, "/api/v1/recurring", withAccount: true)
        if let res { data = res }
        if let err { failure = err }
    }

    private func run(_ path: String, _ body: [String: Any]) async {
        busy = true
        let (res, err) = await api.post(RecurringResponse.self, path, body, withAccount: true)
        busy = false
        if let res {
            data = res
            message = res.message
            failure = nil
            await api.refreshOverview(month: api.overview?.month)       // la previsione di fine mese usa le ricorrenze
        } else {
            failure = err
        }
    }
}

// MARK: - Categorie

struct CategoryNode: Decodable, Identifiable {
    let id: Int
    let name: String
    let kind: String
    let is_active: Bool
    let is_system: Bool
    let count: Int
    let children: [CategoryNode]?
}

struct CategoryTreeResponse: Decodable {
    let ok: Bool?
    let message: String?
    let tree: [CategoryNode]
}

struct CategoriesView: View {
    @EnvironmentObject private var api: APIClient
    @State private var tree: [CategoryNode] = []
    @State private var message: String?
    @State private var failure: String?
    @State private var renaming: CategoryNode?
    @State private var addingTo: CategoryNode?
    @State private var addingMain = false
    @State private var newKind = "expense"
    @State private var text = ""

    var body: some View {
        List {
            Section { Outcome(message: message, failure: failure) }
            ForEach(tree.filter { !$0.is_system }) { parent in
                Section {
                    ForEach(parent.children ?? []) { child in row(child) }
                    Button("Aggiungi sottocategoria") { text = ""; addingTo = parent }
                } header: {
                    HStack {
                        Text(parent.name + (parent.kind == "income" ? " · entrate" : "") + (parent.is_active ? "" : " · disattivata"))
                        Spacer()
                        Menu {
                            Button("Rinomina") { text = parent.name; renaming = parent }
                            Button(parent.is_active ? "Disattiva" : "Riattiva") { Task { await update(parent, "toggle") } }
                        } label: { Image(systemName: "ellipsis.circle") }
                    }
                }
            }
            Section {
                Button("Nuova categoria principale") { text = ""; newKind = "expense"; addingMain = true }
            } footer: {
                Text("Le categorie con movimenti non si cancellano: si possono rinominare o disattivare (spariscono dai menu, i movimenti restano).")
            }
            let system = tree.filter(\.is_system)
            if !system.isEmpty {
                Section("Di sistema (non modificabili)") {
                    ForEach(system) { s in HStack { Text(s.name); Spacer(); Text("\(s.count)").foregroundStyle(.secondary) } }
                }
            }
        }
        .navigationTitle("Categorie")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .alert("Rinomina categoria", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
            TextField("Nome", text: $text)
            Button("Salva") { if let c = renaming { Task { await update(c, "rename", name: text) } } }
            Button("Annulla", role: .cancel) {}
        }
        .alert("Nuova sottocategoria di \(addingTo?.name ?? "")", isPresented: Binding(get: { addingTo != nil }, set: { if !$0 { addingTo = nil } })) {
            TextField("Nome", text: $text)
            Button("Crea") { if let p = addingTo { Task { await add(parent: p.id, kind: p.kind) } } }
            Button("Annulla", role: .cancel) {}
        }
        .alert("Nuova categoria principale", isPresented: $addingMain) {
            TextField("Nome", text: $text)
            Button("Crea come spesa") { Task { await add(parent: nil, kind: "expense") } }
            Button("Crea come entrata") { Task { await add(parent: nil, kind: "income") } }
            Button("Annulla", role: .cancel) {}
        }
    }

    private func row(_ c: CategoryNode) -> some View {
        HStack {
            Text(c.name).foregroundStyle(c.is_active ? .primary : .secondary)
            if !c.is_active { Text("disattivata").font(.caption).foregroundStyle(.secondary) }
            Spacer()
            Text("\(c.count)").font(.caption).foregroundStyle(.secondary)
        }
        .swipeActions {
            Button(c.is_active ? "Disattiva" : "Riattiva") { Task { await update(c, "toggle") } }.tint(.orange)
            Button("Rinomina") { text = c.name; renaming = c }.tint(.blue)
        }
        .contextMenu {
            Button("Rinomina") { text = c.name; renaming = c }
            Button(c.is_active ? "Disattiva" : "Riattiva") { Task { await update(c, "toggle") } }
        }
    }

    private func apply(_ res: CategoryTreeResponse?, _ err: String?) async {
        if let res {
            tree = res.tree
            message = res.message
            failure = nil
            await api.refreshCategories()
        } else {
            failure = err
        }
    }

    private func load() async {
        let (res, err) = await api.get(CategoryTreeResponse.self, "/api/v1/categories/tree")
        if let res { tree = res.tree }
        if let err { failure = err }
    }

    private func update(_ c: CategoryNode, _ action: String, name: String = "") async {
        let (res, err) = await api.post(CategoryTreeResponse.self, "/api/v1/categories/\(c.id)", ["action": action, "name": name])
        await apply(res, err)
    }

    private func add(parent: Int?, kind: String) async {
        var body: [String: Any] = ["name": text, "kind": kind]
        if let parent { body["parent_id"] = parent }
        let (res, err) = await api.post(CategoryTreeResponse.self, "/api/v1/categories", body)
        await apply(res, err)
    }
}

// MARK: - Regole

struct RuleItem: Decodable, Identifiable {
    let id: Int
    let priority: Int
    let enabled: Bool
    let field_label: String
    let match_label: String
    let pattern: String
    let direction: String
    let direction_label: String
    let category: String?
    let to_account: String?
    let amount_min_cents: Int?
    let amount_max_cents: Int?
    let origin_label: String
    let hit_count: Int
}

struct RulesResponse: Decodable {
    struct Choice: Decodable, Hashable {
        let value: String
        let label: String
    }
    let ok: Bool?
    let message: String?
    let fields: [Choice]
    let match_types: [Choice]
    let directions: [Choice]
    let rules: [RuleItem]
}

struct RulesApplyResponse: Decodable {
    let ok: Bool
    let dry_run: Bool
    let changed: Int
    let message: String
}

struct RulesView: View {
    @EnvironmentObject private var api: APIClient
    @State private var data: RulesResponse?
    @State private var message: String?
    @State private var failure: String?
    @State private var adding = false
    @State private var preview: Int?

    var body: some View {
        List {
            Section {
                Outcome(message: message, failure: failure)
                Button("Nuova regola") { adding = true }
                Button("Riapplica regole ai movimenti") { Task { await applyRules(dry: true) } }
            } footer: {
                Text("Le regole si provano in ordine di priorità (numero più basso prima). Le categorie scelte a mano non vengono mai cambiate.")
            }
            if let d = data {
                Section("\(d.rules.count) regole") {
                    ForEach(d.rules) { r in
                        VStack(alignment: .leading, spacing: 3) {
                            Text("\(r.field_label) \(r.match_label) «\(r.pattern)»")
                                .font(.callout)
                                .foregroundStyle(r.enabled ? .primary : .secondary)
                                .lineLimit(3)
                            Text("→ \(r.category ?? "—")\(r.to_account.map { " · verso \($0)" } ?? "")")
                                .font(.footnote)
                            Text([r.direction_label, "priorità \(r.priority)", r.origin_label, "usata \(r.hit_count) volte",
                                  r.enabled ? nil : "disattivata"].compactMap { $0 }.joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        .swipeActions {
                            Button("Elimina", role: .destructive) { Task { await update(r, "delete") } }
                            Button(r.enabled ? "Disattiva" : "Attiva") { Task { await update(r, "toggle") } }.tint(.orange)
                        }
                    }
                }
            } else if failure == nil {
                ProgressView("Caricamento…")
            }
        }
        .navigationTitle("Regole")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .sheet(isPresented: $adding) {
            if let d = data {
                NewRuleSheet(choices: d) { res, err in
                    if let res { data = res; message = res.message; failure = nil; Task { await api.refreshAll() } } else { failure = err }
                }
                .environmentObject(api)
            }
        }
        .alert("Riapplicare le regole?", isPresented: Binding(get: { preview != nil }, set: { if !$0 { preview = nil } })) {
            Button("Riapplica") { Task { await applyRules(dry: false) } }
            Button("Annulla", role: .cancel) {}
        } message: {
            Text("\(preview ?? 0) movimenti cambierebbero categoria. Quelli scelti a mano non vengono toccati.")
        }
    }

    private func load() async {
        let (res, err) = await api.get(RulesResponse.self, "/api/v1/rules")
        if let res { data = res }
        if let err { failure = err }
    }

    private func update(_ r: RuleItem, _ action: String) async {
        let (res, err) = await api.post(RulesResponse.self, "/api/v1/rules/\(r.id)", ["action": action])
        if let res { data = res; message = res.message; failure = nil } else { failure = err }
    }

    private func applyRules(dry: Bool) async {
        let (res, err) = await api.post(RulesApplyResponse.self, "/api/v1/rules/apply", ["dry_run": dry])
        guard let res else { failure = err; return }
        if dry {
            preview = res.changed
        } else {
            message = res.message
            await api.refreshAll()
        }
    }
}

private struct NewRuleSheet: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    let choices: RulesResponse
    let done: (RulesResponse?, String?) -> Void
    @State private var field = "merchant"
    @State private var match = "contains"
    @State private var pattern = ""
    @State private var direction = "any"
    @State private var priority = "100"
    @State private var amountMin = ""
    @State private var amountMax = ""
    @State private var category: CategoryItem?
    @State private var picking = false
    @State private var failure: String?

    var body: some View {
        NavigationStack {
            Form {
                if let failure { ErrorBanner(message: failure) }
                Section("Quando") {
                    Picker("Campo", selection: $field) { ForEach(choices.fields, id: \.self) { Text($0.label).tag($0.value) } }
                    Picker("Confronto", selection: $match) { ForEach(choices.match_types, id: \.self) { Text($0.label).tag($0.value) } }
                    TextField("Testo da cercare (es. esselunga)", text: $pattern)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Picker("Verso", selection: $direction) { ForEach(choices.directions, id: \.self) { Text($0.label).tag($0.value) } }
                }
                Section("Allora") {
                    Button { picking = true } label: {
                        HStack { Text("Categoria").foregroundStyle(.primary); Spacer(); Text(category?.label ?? "scegli").multilineTextAlignment(.trailing) }
                    }
                }
                Section("Facoltativi") {
                    TextField("Importo minimo", text: $amountMin).keyboardType(.numbersAndPunctuation)
                    TextField("Importo massimo", text: $amountMax).keyboardType(.numbersAndPunctuation)
                    TextField("Priorità (100)", text: $priority).keyboardType(.numberPad)
                }
            }
            .navigationTitle("Nuova regola")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annulla") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Crea") { Task { await create() } }
                        .disabled(category == nil || pattern.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .sheet(isPresented: $picking) {
                CategoryPicker(title: "Categoria della regola", selected: category?.id) { category = $0 }.environmentObject(api)
            }
        }
    }

    private func create() async {
        guard let category else { return }
        let (res, err) = await api.post(RulesResponse.self, "/api/v1/rules",
                                        ["field": field, "match_type": match, "pattern": pattern, "category_id": category.id,
                                         "direction": direction, "priority": Int(priority) ?? 100,
                                         "amount_min": amountMin, "amount_max": amountMax])
        if res != nil {
            done(res, nil)
            dismiss()
        } else {
            failure = err
        }
    }
}

// MARK: - Importa da Excel

struct ImportReport: Decodable {
    let period_from: String?
    let period_to: String?
    let rows_total: Int
    let rows_new: Int
    let rows_duplicate: Int
    let rows_error: Int
    let transfers: Int
    let to_review: Int
    let balance_booked_cents: Int?
    let already_imported: Bool
    let warnings: [String]
    let errors: [String]
}

struct ImportPreview: Decodable {
    struct Row: Decodable {
        let booking_date: String
        let amount_cents: Int
        let description: String?
        let needs_review: Bool
        let category: String?
    }
    let ok: Bool
    let token: String
    let filename: String?
    let account: String
    let report: ImportReport
    let new_rows: [Row]
}

struct ImportInfo: Decodable {
    struct Batch: Decodable, Identifiable {
        let id: Int
        let filename: String?
        let account: String?
        let created_at: String?
        let rows_new: Int
        let rows_duplicate: Int
    }
    let accounts: [String]
    let default_account: String
    let max_upload_mb: Int
    let batches: [Batch]
}

struct ImportConfirm: Decodable {
    let ok: Bool
    let message: String
}

struct ImportView: View {
    @EnvironmentObject private var api: APIClient
    @State private var info: ImportInfo?
    @State private var account = ""
    @State private var picking = false
    @State private var preview: ImportPreview?
    @State private var message: String?
    @State private var failure: String?
    @State private var busy = false

    var body: some View {
        List {
            Section { Outcome(message: message, failure: failure) }
            if let p = preview {
                previewSections(p)
            } else {
                Section {
                    if let info, info.accounts.count > 1 {
                        Picker("Conto", selection: $account) { ForEach(info.accounts, id: \.self) { Text($0).tag($0) } }
                    } else {
                        HStack { Text("Conto"); Spacer(); Text(account).foregroundStyle(.secondary) }
                    }
                    Button {
                        picking = true
                    } label: {
                        HStack { Label("Scegli il file della banca", systemImage: "doc.badge.plus"); if busy { Spacer(); ProgressView() } }
                    }
                    .disabled(busy || account.isEmpty)
                } footer: {
                    Text("File «I miei movimenti» esportato dalla banca (Excel o CSV, al massimo \(info?.max_upload_mb ?? 10) MB). Prima vedi un'anteprima: nulla viene salvato finché non confermi, e i movimenti già presenti non vengono duplicati.")
                }
                if let info, !info.batches.isEmpty {
                    Section("Ultimi import") {
                        ForEach(info.batches) { b in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(b.filename ?? "file").font(.callout).lineLimit(1)
                                Text("\(EUR.dateLabel(b.created_at)) · \(b.account ?? "") · \(b.rows_new) nuovi, \(b.rows_duplicate) già presenti")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle("Importa da Excel")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .fileImporter(isPresented: $picking, allowedContentTypes: [.spreadsheet, .commaSeparatedText, .data]) { result in
            if case .success(let url) = result { Task { await upload(url) } }
        }
    }

    @ViewBuilder
    private func previewSections(_ p: ImportPreview) -> some View {
        Section("Anteprima · \(p.filename ?? "file") → \(p.account)") {
            fact("Periodo", "\(p.report.period_from.map { EUR.dateLabel($0) } ?? "—") → \(p.report.period_to.map { EUR.dateLabel($0) } ?? "—")")
            fact("Nuovi movimenti", "\(p.report.rows_new)")
            fact("Già presenti", "\(p.report.rows_duplicate)")
            fact("Da rivedere", "\(p.report.to_review)")
            if p.report.rows_error > 0 { fact("Righe con errori", "\(p.report.rows_error)") }
            if let b = p.report.balance_booked_cents { fact("Saldo contabile dal file", EUR.string(cents: b)) }
            if p.report.already_imported { Text("Questo file era già stato importato.").font(.footnote).foregroundStyle(Palette.warn) }
            ForEach(p.report.warnings, id: \.self) { Text("Attenzione: \($0)").font(.footnote).foregroundStyle(Palette.warn) }
            ForEach(p.report.errors, id: \.self) { Text($0).font(.footnote).foregroundStyle(Palette.bad) }
        }
        Section {
            Button("Conferma l'import di \(p.report.rows_new) movimenti") { Task { await confirm(p) } }
                .disabled(busy || p.report.rows_new == 0)
            Button("Annulla", role: .destructive) { Task { await cancel(p) } }
        }
        if !p.new_rows.isEmpty {
            Section("Movimenti che verrebbero aggiunti") {
                ForEach(Array(p.new_rows.prefix(60).enumerated()), id: \.offset) { _, r in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(r.description ?? "—").font(.callout).lineLimit(2)
                            Text("\(EUR.dateLabel(r.booking_date)) · \(r.category ?? "—")\(r.needs_review ? " · da rivedere" : "")")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        AmountText(cents: r.amount_cents)
                    }
                }
            }
        }
    }

    private func fact(_ label: String, _ value: String) -> some View {
        HStack { Text(label).foregroundStyle(.secondary); Spacer(); Text(value).monospacedDigit() }
    }

    private func load() async {
        let (res, err) = await api.get(ImportInfo.self, "/api/v1/import")
        if let res {
            info = res
            if account.isEmpty { account = res.accounts.contains(res.default_account) ? res.default_account : (res.accounts.first ?? "") }
        }
        if let err { failure = err }
    }

    private func upload(_ url: URL) async {
        busy = true
        message = nil
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        guard let data = try? Data(contentsOf: url) else {
            busy = false
            failure = "Non riesco a leggere il file scelto."
            return
        }
        let (res, err) = await api.uploadImport(data: data, filename: url.lastPathComponent, account: account)
        busy = false
        preview = res
        failure = err
    }

    private func confirm(_ p: ImportPreview) async {
        busy = true
        let (res, err) = await api.post(ImportConfirm.self, "/api/v1/import/confirm", ["token": p.token])
        busy = false
        if let res {
            preview = nil
            message = res.message
            failure = nil
            await load()
            await api.refreshAll()
        } else {
            failure = err
        }
    }

    private func cancel(_ p: ImportPreview) async {
        _ = await api.post(SimpleResult.self, "/api/v1/import/cancel", ["token": p.token])
        preview = nil
        message = nil
        failure = nil
    }
}

// MARK: - Uso AI (stessi dati della pagina «Uso AI» del sito: GET /api/v1/ai/usage)

struct AIUsageEvent: Decodable {
    let at_local: String?
    let text: String?
}

struct AIUsageDay: Decodable, Identifiable {
    var id: String { day }
    let day: String
    let calls: Int
    let errors: Int
    let rate_limited: Int
    var dayNumber: Int { Int(day.suffix(2)) ?? 0 }
}

struct AIUsageResponse: Decodable {
    struct Mode: Decodable {
        let free_only: Bool
        let model: String?
        let grounding: Bool
        let min_interval_seconds: Double
    }
    struct Today: Decodable {
        let calls: Int
        let cap: Int
        let pct: Int
        let errors: Int
        let rate_limited: Int
        let resets_at_local: String
    }
    struct Month: Decodable {
        let month: String
        let calls: Int
        let errors: Int
        let rate_limited: Int
        let tokens_in: Int
        let tokens_out: Int
        let days: [AIUsageDay]
    }
    let state: String
    let state_label: String
    let suspended_reason: String?
    let mode: Mode
    let today: Today
    let month: Month
    let last_error: AIUsageEvent?
    let last_429: AIUsageEvent?
    let reminder: String
}

struct AIUsageView: View {
    @EnvironmentObject private var api: APIClient
    @State private var data: AIUsageResponse?
    @State private var failure: String?

    private static let numbers: NumberFormatter = {
        let f = NumberFormatter()
        f.locale = Locale(identifier: "it_IT")
        f.numberStyle = .decimal
        f.usesGroupingSeparator = true
        f.minimumGroupingDigits = 1
        return f
    }()

    private static let seriesOk = Color(red: 0.039, green: 0.604, blue: 0.627)
    private static let seriesBad = Color(red: 0.851, green: 0.467, blue: 0.024)

    private func n(_ v: Int) -> String { Self.numbers.string(from: NSNumber(value: v)) ?? "\(v)" }

    private func stateColor(_ s: String) -> Color {
        s == "active" ? Palette.ok : (s == "suspended" ? Palette.bad : (s == "paused" ? Palette.warn : .secondary))
    }

    var body: some View {
        List {
            if let failure { Section { ErrorBanner(message: failure) } }
            if let d = data {
                Section {
                    HStack {
                        Text("Stato")
                        Spacer()
                        Text(d.state_label)
                            .fontWeight(.semibold)
                            .foregroundStyle(stateColor(d.state))
                            .multilineTextAlignment(.trailing)
                    }
                    .accessibilityIdentifier("ai-stato")
                    LabeledContent("Solo gratuito", value: d.mode.free_only ? "sì" : "no")
                    LabeledContent("Modello", value: d.mode.model ?? "–")
                    LabeledContent("Ricerca web", value: d.mode.grounding ? "sì" : "no")
                    if d.mode.min_interval_seconds > 0 {
                        LabeledContent("Pausa tra richieste", value: "\(Int(d.mode.min_interval_seconds)) secondi")
                    }
                } footer: {
                    if d.state == "suspended" || d.state == "paused" { Text("Orario italiano. \(d.suspended_reason ?? "")") }
                }
                Section {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text("Richieste")
                            Spacer()
                            Text("\(d.today.calls) / \(d.today.cap)").fontWeight(.semibold).monospacedDigit()
                        }
                        ProgressView(value: Double(min(d.today.pct, 100)), total: 100)
                            .tint(d.today.pct >= 100 ? Palette.bad : (d.today.pct >= 80 ? Palette.warnFill : Color.accentColor))
                    }
                    .accessibilityIdentifier("ai-oggi")
                    if d.today.errors > 0 {
                        LabeledContent("Errori oggi", value: "\(d.today.errors) (risposte 429: \(d.today.rate_limited))")
                    }
                } header: {
                    Text("Oggi")
                } footer: {
                    Text("Il conteggio segue il giorno della quota di Gemini (ora del Pacifico): si azzera il \(d.today.resets_at_local), ora italiana.")
                }
                Section(EUR.monthLabel(d.month.month)) {
                    LabeledContent("Richieste", value: n(d.month.calls))
                    LabeledContent("Errori", value: n(d.month.errors))
                    LabeledContent("Risposte 429", value: n(d.month.rate_limited))
                    LabeledContent("Token inviati", value: n(d.month.tokens_in))
                    LabeledContent("Token ricevuti", value: n(d.month.tokens_out))
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Richieste per giorno").font(.caption).foregroundStyle(.secondary)
                        Chart {
                            ForEach(d.month.days) { day in
                                BarMark(x: .value("Giorno", day.dayNumber), y: .value("Richieste", max(day.calls - day.errors, 0)))
                                    .foregroundStyle(by: .value("Esito", "Riuscite"))
                                BarMark(x: .value("Giorno", day.dayNumber), y: .value("Richieste", min(day.errors, day.calls)))
                                    .foregroundStyle(by: .value("Esito", "Errori"))
                            }
                            if d.today.cap > 0 {
                                RuleMark(y: .value("Tetto", d.today.cap))
                                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                                    .foregroundStyle(Palette.bad)
                                    .annotation(position: .top, alignment: .leading) {
                                        Text("tetto \(d.today.cap)").font(.caption2).foregroundStyle(.secondary)
                                    }
                            }
                        }
                        .chartForegroundStyleScale(["Riuscite": Self.seriesOk, "Errori": Self.seriesBad])   // come sul sito: verde acqua e ambra
                        .chartXScale(domain: 0.5...(Double(max(d.month.days.count, 28)) + 0.5))
                        .chartXAxis { AxisMarks(values: [1, 5, 10, 15, 20, 25, 30]) }
                        .chartYScale(domain: 0...max(d.today.cap + 4, (d.month.days.map(\.calls).max() ?? 0) + 1))
                        .frame(height: 170)
                        .accessibilityIdentifier("ai-grafico")
                    }
                    .padding(.vertical, 4)
                }
                Section("Ultimi problemi") {
                    event("Ultimo errore", d.last_error)
                    event("Ultimo 429", d.last_429)
                }
                Section {
                    Label(d.reminder, systemImage: "exclamationmark.triangle")
                        .font(.callout)
                        .foregroundStyle(.primary)
                }
            } else if failure == nil {
                ProgressView("Caricamento…")
            }
        }
        .navigationTitle("Uso AI")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    @ViewBuilder private func event(_ title: String, _ e: AIUsageEvent?) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(title)
                Spacer()
                Text(e?.at_local ?? "nessuno").foregroundStyle(.secondary)
            }
            if let t = e?.text {
                Text(t).font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func load() async {
        let (d, err) = await api.get(AIUsageResponse.self, "/api/v1/ai/usage")
        if let d { data = d }
        failure = err
    }
}
