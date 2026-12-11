import Charts
import SwiftUI

/// Report: spesa per categoria mese per mese e contanti vs elettronico, come la pagina Report del sito.
struct ReportView: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.colorScheme) private var scheme
    @State private var month: String?
    @State private var months = 6
    @State private var tablePosition = ScrollPosition(edge: .leading)
    @State private var tableWidth: CGFloat = 0
    @State private var section = ReportView.initialSection

    /// Le due schede in alto: il Report di sempre e le Statistiche.
    enum Section: String, CaseIterable { case report = "Report", stats = "Statistiche" }

    private static var initialSection: Section {
        #if DEBUG
        if APIClient.debugEnv["TRACCIA_DEBUG_REPORT"] == "stats" { return .stats }
        #endif
        return .report
    }

    var body: some View {
        ZStack {
            TracciaBackground()
            VStack(spacing: 0) {
                Picker("Sezione", selection: $section) {
                    ForEach(Section.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal)
                .padding(.vertical, 8)
                .accessibilityIdentifier("sezione-report")
                if section == .report { reportContent } else { StatsView() }
            }
        }
        .navigationTitle("Report")
        .navigationBarTitleDisplayMode(.inline)
        .tracciaDestinations()
        .task { if api.report == nil { await reload() } }
    }

    /// Il Report com'era: spesa per categoria mese per mese e contanti vs elettronico.
    private var reportContent: some View {
        ScrollView {
            VStack(spacing: 14) {
                controls
                if let r = api.report {
                    trendCard(r)
                    splitCard(r)
                    if let off = r.off_totals, !off.isEmpty { offTotalsCard(off, period: r.period) }
                } else if let error = api.errorMessage {
                    ErrorBanner(message: error)
                } else {
                    ProgressView("Caricamento…").padding(.top, 40)
                }
            }
            .padding()
        }
        .refreshable { await reload() }
    }

    private func reload() async { await api.refreshReport(month: month, months: months) }
    private var current: String { api.report?.month ?? month ?? "" }

    private var controls: some View {
        VStack(spacing: 10) {
            HStack {
                Button { shiftMonth(-1) } label: {
                    Label("Mese precedente", systemImage: "chevron.left").labelStyle(.iconOnly)
                }
                .buttonStyle(.glass)
                Spacer()
                VStack(spacing: 0) {
                    Text("fino a \(EUR.monthLabel(current))").font(.headline)
                    Text(api.report?.account_id == nil ? "tutti i conti" : (api.accounts.first { $0.id == api.report?.account_id }?.name ?? ""))
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button { shiftMonth(1) } label: {
                    Label("Mese successivo", systemImage: "chevron.right").labelStyle(.iconOnly)
                }
                .buttonStyle(.glass)
            }
            Picker("Periodo", selection: $months) {
                ForEach([3, 6, 12, 24], id: \.self) { n in Text("\(n) mesi").tag(n) }
            }
            .pickerStyle(.segmented)
            .onChange(of: months) { Task { await reload() } }
        }
    }

    private func shiftMonth(_ delta: Int) {
        let parts = current.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2 else { return }
        let idx = parts[0] * 12 + (parts[1] - 1) + delta
        month = String(format: "%04d-%02d", idx / 12, idx % 12 + 1)
        Task { await reload() }
    }

    // MARK: - Spesa per categoria, mese per mese (tabella a intensità di colore)

    private let nameWidth: CGFloat = 112
    private let cellWidth: CGFloat = 70
    private let headHeight: CGFloat = 40

    private func trendCard(_ r: ReportResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Spesa per categoria, mese per mese").font(.headline)
                Text("Intensità del colore = spesa più alta. Scorri di lato per vedere tutti i mesi; tocca un importo per i movimenti.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                if r.rows.isEmpty {
                    Text("Nessuna spesa nel periodo.").foregroundStyle(.secondary)
                } else {
                    HStack(alignment: .top, spacing: 0) {
                        // colonna fissa: categorie
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Categoria").font(.caption2).foregroundStyle(.secondary).frame(height: headHeight, alignment: .bottomLeading)
                            ForEach(r.rows) { row in
                                Text(row.name).font(.footnote).lineLimit(2).minimumScaleFactor(0.8)
                                    .frame(width: nameWidth, height: 34, alignment: .leading)
                            }
                        }
                        // all'apertura si vedono gli ultimi mesi (i più recenti a destra, come sul sito)
                        ScrollView(.horizontal, showsIndicators: false) {
                            VStack(alignment: .leading, spacing: 4) {
                                header(r)
                                ForEach(r.rows) { row in dataRow(row, r) }
                            }
                        }
                        .scrollPosition($tablePosition)
                        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width in
                            tableWidth = width
                            showLatestMonths(r)
                        }
                        .onChange(of: "\(r.month)-\(r.months)-\(r.account_id ?? 0)") { showLatestMonths(r) }
                    }
                    Text(legend(r)).font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    /// Porta la tabella sull'ultimo mese del periodo (bordo destro), lasciando a destra medie e variazioni.
    private func showLatestMonths(_ r: ReportResponse) {
        let monthsWidth = CGFloat(r.period.count) * (cellWidth + 4)
        tablePosition.scrollTo(x: max(0, monthsWidth - tableWidth))
    }

    private func header(_ r: ReportResponse) -> some View {
        HStack(spacing: 4) {
            ForEach(r.period, id: \.self) { m in
                VStack(spacing: 0) {
                    Text(EUR.monthShort(m))
                    if m == r.coverage.partial_first { Text("parziale").font(.system(size: 9)) }
                    else if m == r.coverage.in_progress { Text("in corso").font(.system(size: 9)) }
                }
                .frame(width: cellWidth, height: headHeight, alignment: .bottom)
            }
            Text("Media").frame(width: cellWidth, height: headHeight, alignment: .bottom)
            Text("Vs mese\nprec.").multilineTextAlignment(.center).frame(width: 70, height: headHeight, alignment: .bottom)
            Text("Ultimo\nvs media").multilineTextAlignment(.center).frame(width: 70, height: headHeight, alignment: .bottom)
        }
        .font(.caption2)
        .lineLimit(2)
        .fixedSize(horizontal: false, vertical: true)
        .foregroundStyle(.secondary)
    }

    private func dataRow(_ row: ReportRow, _ r: ReportResponse) -> some View {
        HStack(spacing: 4) {
            ForEach(Array(r.period.enumerated()), id: \.offset) { i, m in
                let v = row.amounts[i]
                if r.coverage.nodata.contains(m) {
                    Text("n/d").font(.caption).foregroundStyle(.tertiary).frame(width: cellWidth, height: 34)
                } else if m == r.coverage.partial_first {
                    Text(v > 0 ? EUR.plain(cents: v) : "–").font(.caption).foregroundStyle(.secondary)
                        .frame(width: cellWidth, height: 34)
                } else {
                    let level = v > 0 ? min(5, Int((Double(v) * 5 / Double(max(r.col_max, 1))).rounded(.up))) : 0
                    NavigationLink(value: TxFilter(title: row.name, month: m, categoryId: row.category_id,
                                                   direction: "out", accountId: r.account_id)) {
                        Text(v > 0 ? EUR.plain(cents: v) : "–")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(heatInk(level))
                            .frame(width: cellWidth, height: 34)
                            .background(heat(level), in: .rect(cornerRadius: 6))
                    }
                    .buttonStyle(.plain)
                }
            }
            Text(row.avg_months > 0 ? EUR.plain(cents: row.average) : "–").font(.caption).monospacedDigit()
                .frame(width: cellWidth, height: 34)
            Group {
                if let p = row.vs_prev { Trend(pct: p) }
                else if row.vs_prev_new { Text("nuova").foregroundStyle(Palette.warn) }
                else { Text("–").foregroundStyle(.secondary) }
            }
            .font(.caption)
            .frame(width: 70, height: 34)
            Group {
                if let p = row.vs_avg { Trend(pct: p) } else { Text("–").foregroundStyle(.secondary) }
            }
            .font(.caption)
            .frame(width: 70, height: 34)
        }
    }

    private func legend(_ r: ReportResponse) -> String {
        var parts = ["Media = media dei mesi in cui c'è stata spesa in quella categoria"]
        if !r.coverage.nodata.isEmpty { parts.append("«n/d» = nessun dato del conto in quel mese") }
        if r.coverage.partial_first != nil { parts.append("il primo mese è «parziale» e non entra nella media") }
        if r.coverage.in_progress != nil { parts.append("il mese «in corso» entra nella media ma non è finito") }
        return parts.joined(separator: "; ") + ". In arancio gli aumenti oltre il 20%, in verde i cali oltre il 20%."
    }

    /// stesse cinque intensità di blu del sito
    private func heat(_ level: Int) -> Color {
        let light: [UInt32] = [0xDBE9FB, 0xB3D0F5, 0x7FB0EE, 0x3F8AE3, 0x256ABF]
        let dark: [UInt32] = [0x143A6B, 0x184F95, 0x1C5CAB, 0x256ABF, 0x2A78D6]
        guard level > 0 else { return .clear }
        let hex = (scheme == .dark ? dark : light)[level - 1]
        return Color(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }

    private func heatInk(_ level: Int) -> Color {
        if level == 0 { return .secondary }
        return scheme == .dark || level >= 4 ? .white : Color(white: 0.08)
    }

    // MARK: - Fuori dai totali (partite di giro)

    private func offTotalsCard(_ groups: [ReportResponse.OffTotals], period: [String]) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Fuori dai totali").font(.headline)
                if let a = period.first, let b = period.last {
                    Text("\(EUR.monthShort(a)) – \(EUR.monthShort(b)) · non contano in entrate, uscite e budget; contano nel saldo")
                        .font(.caption).foregroundStyle(.secondary)
                }
                ForEach(groups) { g in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(g.name).font(.subheadline.weight(.semibold))
                            Spacer()
                            Text("\(g.count) mov.").font(.caption).foregroundStyle(.secondary)
                        }
                        offRow("Entrate", g.income_cents)
                        offRow("Uscite", g.expense_cents)
                        HStack {
                            Text("Differenza").font(.footnote.weight(.semibold))
                            Spacer()
                            Text((g.diff_cents > 0 ? "+" : "") + EUR.string(cents: g.diff_cents))
                                .font(.footnote.weight(.semibold)).monospacedDigit()
                                .foregroundStyle(g.diff_cents == 0 ? AnyShapeStyle(.primary)
                                                 : (g.diff_cents > 0 ? AnyShapeStyle(Palette.ok) : AnyShapeStyle(.orange)))
                        }
                        ForEach(g.subcategories) { s in
                            HStack {
                                Text(s.name).font(.caption).foregroundStyle(.secondary)
                                Spacer()
                                Text(EUR.string(cents: s.income_cents - s.expense_cents))
                                    .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                            }
                        }
                    }
                    .padding(.top, 2)
                }
                Text("Differenza = entrate − uscite del periodo: se è zero i conti tornano; negativa se hai anticipato tu.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func offRow(_ label: String, _ cents: Int) -> some View {
        HStack {
            Text(label).font(.footnote)
            Spacer()
            Text(EUR.string(cents: cents)).font(.footnote).monospacedDigit()
        }
    }

    // MARK: - Contanti vs pagamenti elettronici

    private func splitCard(_ r: ReportResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Contanti vs pagamenti elettronici").font(.headline)
                Text("sempre su tutti i conti").font(.caption).foregroundStyle(.secondary)
                HStack(spacing: 14) {
                    LegendSwatch(color: Color("Entrate"), label: "Elettronico")
                    LegendSwatch(color: Color("Uscite"), label: "Contanti")
                }
                ForEach(r.split) { s in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(EUR.monthShort(s.month)).font(.footnote)
                            Spacer()
                            Text(EUR.string(cents: s.total)).font(.footnote).monospacedDigit()
                            Text("\(s.cash_pct)% contanti").font(.caption).foregroundStyle(.secondary)
                                .frame(width: 92, alignment: .trailing)
                        }
                        GeometryReader { geo in
                            HStack(spacing: 0) {
                                if s.total > 0 {
                                    Rectangle().fill(Color("Entrate")).frame(width: geo.size.width * CGFloat(100 - s.cash_pct) / 100)
                                    Rectangle().fill(Color("Uscite"))
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(.quaternary)
                            .clipShape(Capsule())
                        }
                        .frame(height: 8)
                    }
                }
                Text("I prelievi bancomat non contano come spesa: contano le spese registrate sul conto Contanti e i «Contanti non tracciati» delle riconciliazioni.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }
}

private struct Trend: View {
    let pct: Int

    var body: some View {
        Text("\(pct > 0 ? "▲ +" : pct < 0 ? "▼ " : "")\(pct)%")
            .monospacedDigit()
            .foregroundStyle(pct > 20 ? AnyShapeStyle(Palette.warn) : pct < -20 ? AnyShapeStyle(Palette.ok) : AnyShapeStyle(.secondary))
    }
}

private struct LegendSwatch: View {
    let color: Color
    let label: String

    var body: some View {
        HStack(spacing: 5) {
            RoundedRectangle(cornerRadius: 2).fill(color).frame(width: 10, height: 10)
            Text(label).font(.caption).foregroundStyle(.secondary)
        }
    }
}

// MARK: - Statistiche (GET /api/v1/stats: gli stessi dati della sezione Statistiche del sito)

struct StatsMerchant: Decodable, Identifiable {
    let key: String
    let label: String
    let amount_cents: Int
    let count: Int
    var id: String { key }
}

struct StatsMerchantOption: Decodable, Identifiable {
    let key: String
    let label: String
    var id: String { key }
}

struct StatsSub: Decodable, Identifiable {
    let category_id: Int?
    let name: String
    let parent_id: Int?
    let parent: String?
    let is_parent: Bool
    let amount_cents: Int
    let count: Int
    let pct: Int
    var id: Int { category_id ?? -1 }
}

struct StatsMonth: Decodable, Identifiable {
    let month: String
    let income_cents: Int
    let expense_cents: Int
    var id: String { month }
}

struct StatsTxPage: Decodable {
    let items: [Transaction]
    let total: Int
    let has_more: Bool
}

struct StatsResponse: Decodable {
    let period: [String]
    let month_from: String
    let month_to: String
    let months: Int?
    let account_id: Int?
    let category_id: Int?
    let subcategory_id: Int?
    let merchant: String?
    let expense_total_cents: Int
    let income_total_cents: Int
    let expense_count: Int
    let monthly_average_cents: Int
    let average_months: Int
    let max_expense: Transaction?
    let top_merchants: [StatsMerchant]
    let by_subcategory: [StatsSub]
    let monthly: [StatsMonth]
    let merchant_options: [StatsMerchantOption]
    let transactions: StatsTxPage
}

/// Statistiche di spesa: filtri (periodo, categoria, sottocategoria, esercente), totali, top esercenti,
/// ripartizione per sottocategoria, grafico per mese e movimenti filtrati.
struct StatsView: View {
    @EnvironmentObject private var api: APIClient
    @State private var period = StatsView.initialPeriod   // 3, 6, 12, 24 oppure 0 = intervallo libero
    @State private var from = StatsView.monthString(-5)
    @State private var to = StatsView.monthString(0)
    @State private var categoryId: Int?
    @State private var subcategoryId: Int?
    @State private var merchant: String?
    @State private var data: StatsResponse?
    @State private var items: [Transaction] = []
    @State private var error: String?
    @State private var loading = false
    @State private var loadingMore = false
    @State private var pickedMonth: String?

    private static var initialPeriod: Int {
        #if DEBUG
        if let n = APIClient.debugEnv["TRACCIA_DEBUG_STATS_PERIOD"].flatMap(Int.init) { return n }
        #endif
        return 6
    }

    private static func monthString(_ delta: Int) -> String {
        let c = Calendar.current.dateComponents([.year, .month], from: Date())
        let idx = (c.year ?? 2026) * 12 + ((c.month ?? 1) - 1) + delta
        return String(format: "%04d-%02d", idx / 12, idx % 12 + 1)
    }

    /// Mesi tra cui scegliere per l'intervallo libero: gli ultimi 5 anni, dal più recente.
    private var monthChoices: [String] { (0..<60).map { Self.monthString(-$0) } }

    private var parents: [CategoryItem] { api.categories.filter { $0.is_parent == true } }
    private var children: [CategoryItem] {
        guard let p = parents.first(where: { $0.id == categoryId }) else { return [] }
        return api.categories.filter { $0.group == p.group && $0.is_parent != true }
    }
    private var filterKey: String {
        "\(period)|\(from)|\(to)|\(categoryId ?? 0)|\(subcategoryId ?? 0)|\(merchant ?? "")|\(api.selectedAccount ?? "")"
    }
    private var hasFilters: Bool { categoryId != nil || merchant != nil || period != 6 }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 14) {
                    filtersCard
                    if let d = data {
                        tiles(d)
                        subcategoriesCard(d).id("sub")
                        merchantsCard(d)
                        chartCard(d).id("chart")
                        transactionsCard(d).id("list")
                    } else if let error {
                        ErrorBanner(message: error)
                    } else {
                        ProgressView("Caricamento…").padding(.top, 40)
                    }
                }
                .padding()
                .padding(.bottom, 12)
            }
            .refreshable { await load() }
            .task(id: filterKey) {
                if api.categories.isEmpty { await api.refreshCategories() }
                await load()
                #if DEBUG
                if let target = APIClient.debugEnv["TRACCIA_DEBUG_SCROLL"], !target.isEmpty {
                    try? await Task.sleep(for: .milliseconds(400))
                    proxy.scrollTo(target, anchor: target == "list" ? .top : .bottom)
                    if APIClient.debugEnv["TRACCIA_DEBUG_SELECT"] == "1" { pickedMonth = data?.monthly.last?.month }
                }
                #endif
            }
        }
    }

    private func query(offset: Int) -> [URLQueryItem] {
        var q: [URLQueryItem] = period == 0
            ? [URLQueryItem(name: "from", value: from), URLQueryItem(name: "to", value: to)]
            : [URLQueryItem(name: "months", value: "\(period)")]
        if let categoryId { q.append(URLQueryItem(name: "category", value: "\(categoryId)")) }
        if let subcategoryId { q.append(URLQueryItem(name: "subcategory", value: "\(subcategoryId)")) }
        if let merchant { q.append(URLQueryItem(name: "merchant", value: merchant)) }
        q.append(URLQueryItem(name: "offset", value: "\(offset)"))
        return q
    }

    private func load() async {
        loading = true
        let (res, err) = await api.get(StatsResponse.self, "/api/v1/stats", query(offset: 0), withAccount: true)
        loading = false
        if let res {
            data = res
            items = res.transactions.items
            error = nil
            if let m = pickedMonth, !res.period.contains(m) { pickedMonth = nil }
        } else {
            error = err ?? "Statistiche non disponibili."
            if data == nil { items = [] }
        }
    }

    private func loadMore() async {
        loadingMore = true
        let (res, _) = await api.get(StatsResponse.self, "/api/v1/stats", query(offset: items.count), withAccount: true)
        loadingMore = false
        if let res { items += res.transactions.items }
    }

    // MARK: Filtri

    private var filtersCard: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 2) {
                HStack {
                    Text("Filtri").font(.headline)
                    if loading { ProgressView().controlSize(.small) }
                    Spacer()
                    if hasFilters {
                        Button("Azzera") {
                            period = 6; categoryId = nil; subcategoryId = nil; merchant = nil
                        }
                        .font(.footnote)
                        .accessibilityIdentifier("azzera-filtri")
                    }
                }
                FilterRow(label: "Periodo") {
                    Picker("Periodo", selection: $period) {
                        ForEach([3, 6, 12, 24], id: \.self) { Text("ultimi \($0) mesi").tag($0) }
                        Text("intervallo libero").tag(0)
                    }
                    .accessibilityIdentifier("filtro-periodo")
                }
                if period == 0 {
                    FilterRow(label: "Da") {
                        Picker("Da", selection: $from) {
                            ForEach(monthChoices, id: \.self) { Text(EUR.monthLabel($0)).tag($0) }
                        }
                    }
                    FilterRow(label: "A") {
                        Picker("A", selection: $to) {
                            ForEach(monthChoices, id: \.self) { Text(EUR.monthLabel($0)).tag($0) }
                        }
                    }
                }
                FilterRow(label: "Categoria") {
                    // scegliendo un'altra categoria la sottocategoria si azzera
                    Picker("Categoria", selection: Binding(get: { categoryId },
                                                           set: { categoryId = $0; subcategoryId = nil })) {
                        Text("tutte").tag(Int?.none)
                        ForEach(parents) { Text($0.label).tag(Int?.some($0.id)) }
                    }
                    .accessibilityIdentifier("filtro-categoria")
                }
                FilterRow(label: "Sottocategoria") {
                    Picker("Sottocategoria", selection: $subcategoryId) {
                        Text("tutte").tag(Int?.none)
                        ForEach(children) { c in
                            Text(c.label.components(separatedBy: " › ").last ?? c.label).tag(Int?.some(c.id))
                        }
                    }
                    .disabled(children.isEmpty)
                    .accessibilityIdentifier("filtro-sottocategoria")
                }
                FilterRow(label: "Esercente") {
                    Picker("Esercente", selection: $merchant) {
                        Text("tutti").tag(String?.none)
                        ForEach(data?.merchant_options ?? []) { Text($0.label).tag(String?.some($0.key)) }
                    }
                    .accessibilityIdentifier("filtro-esercente")
                }
            }
        }
    }

    // MARK: Totali

    private func tiles(_ d: StatsResponse) -> some View {
        let n = d.period.count
        return VStack(spacing: 10) {
            Text(d.month_from == d.month_to ? EUR.monthLabel(d.month_from)
                                            : "\(EUR.monthLabel(d.month_from)) – \(EUR.monthLabel(d.month_to))")
                .font(.footnote).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 10) {
                StatTile(label: "Totale speso", value: EUR.string(cents: d.expense_total_cents),
                         sub: "\(d.expense_count) \(d.expense_count == 1 ? "spesa" : "spese") in \(n) \(n == 1 ? "mese" : "mesi")",
                         background: Palette.tileOut)
                StatTile(label: "Media mensile",
                         value: d.average_months > 0 ? EUR.string(cents: d.monthly_average_cents) : "–",
                         sub: d.average_months > 0 ? "su \(d.average_months) \(d.average_months == 1 ? "mese" : "mesi") con dati"
                                                   : "nessun mese con dati")
            }
            HStack(spacing: 10) {
                if let t = d.max_expense {
                    NavigationLink(value: TxRoute(id: t.id)) {
                        StatTile(label: "Spesa più alta", value: EUR.string(cents: -t.amount_cents),
                                 sub: "\(t.description) · \(EUR.dateLabel(t.booking_date))")
                    }
                    .buttonStyle(.plain)
                } else {
                    StatTile(label: "Spesa più alta", value: "–", sub: "nessuna spesa")
                }
                StatTile(label: "Entrate nel periodo", value: EUR.string(cents: d.income_total_cents),
                         sub: "con gli stessi filtri", background: Palette.tileIn)
            }
        }
    }

    // MARK: Ripartizione ed esercenti

    private func subcategoriesCard(_ d: StatsResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Ripartizione per sottocategoria").font(.headline)
                if d.by_subcategory.isEmpty {
                    Text("Nessuna spesa con questi filtri.").font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(d.by_subcategory) { r in
                    Button {
                        guard r.category_id != nil else { return }
                        categoryId = r.parent_id
                        subcategoryId = r.is_parent ? nil : r.category_id
                    } label: {
                        StatBar(name: r.name,
                                note: r.is_parent ? "generale" : (d.category_id == nil ? r.parent : nil),
                                amount: r.amount_cents, trailing: "\(r.pct)%", fraction: Double(r.pct) / 100)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func merchantsCard(_ d: StatsResponse) -> some View {
        let top = max(d.top_merchants.map(\.amount_cents).max() ?? 1, 1)
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Top esercenti").font(.headline)
                if d.top_merchants.isEmpty {
                    Text("Nessun esercente con questi filtri.").font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(d.top_merchants) { m in
                    Button { merchant = m.key } label: {
                        StatBar(name: m.label, note: nil, amount: m.amount_cents, trailing: "\(m.count)×",
                                fraction: Double(m.amount_cents) / Double(top))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: Grafico per mese

    private let monthWidth: CGFloat = 46

    private func chartCard(_ d: StatsResponse) -> some View {
        let picked = d.monthly.first { $0.month == pickedMonth }
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Entrate e uscite per mese").font(.headline)
                HStack(spacing: 14) {
                    LegendSwatch(color: Color("Entrate"), label: "Entrate")
                    LegendSwatch(color: Color("Uscite"), label: "Uscite")
                }
                Group {
                    if let m = picked {
                        HStack(spacing: 10) {
                            Text(EUR.monthShort(m.month)).bold()
                            Text(EUR.string(cents: m.income_cents)).foregroundStyle(Color("Entrate"))
                            Text(EUR.string(cents: m.expense_cents)).foregroundStyle(Color("Uscite"))
                            Text("netto \(EUR.signed(cents: m.income_cents - m.expense_cents))")
                        }
                        .monospacedDigit().lineLimit(1).minimumScaleFactor(0.7)
                    } else {
                        Text("Tocca un mese per vedere entrate, uscite e netto.").foregroundStyle(.secondary)
                    }
                }
                .font(.footnote)
                .frame(height: 18, alignment: .leading)
                .accessibilityIdentifier("dettaglio-mese")

                GeometryReader { geo in
                    // con molti mesi il grafico scorre di lato e parte dai più recenti: le barre restano leggibili
                    ScrollView(.horizontal, showsIndicators: false) {
                        chart(d, picked: picked)
                            .frame(width: max(geo.size.width, CGFloat(d.monthly.count) * monthWidth + 44), height: 220)
                    }
                    .defaultScrollAnchor(.trailing)
                }
                .frame(height: 220)
                if d.monthly.count > 6 {
                    Text("Scorri di lato per i mesi precedenti.").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func chart(_ d: StatsResponse, picked: StatsMonth?) -> some View {
        Chart {
            ForEach(d.monthly) { m in
                BarMark(x: .value("Mese", m.month), y: .value("Importo", Double(m.income_cents) / 100), width: .ratio(0.86))
                    .foregroundStyle(Color("Entrate"))
                    .position(by: .value("Tipo", "Entrate"))
                    .cornerRadius(3)
                    .opacity(picked == nil || picked?.month == m.month ? 1 : 0.45)
                BarMark(x: .value("Mese", m.month), y: .value("Importo", Double(m.expense_cents) / 100), width: .ratio(0.86))
                    .foregroundStyle(Color("Uscite"))
                    .position(by: .value("Tipo", "Uscite"))
                    .cornerRadius(3)
                    .opacity(picked == nil || picked?.month == m.month ? 1 : 0.45)
            }
        }
        .chartLegend(.hidden)
        .chartXAxis {
            AxisMarks { value in
                AxisValueLabel {
                    if let m = value.as(String.self) { Text(EUR.monthShort(m)).font(.caption2) }
                }
            }
        }
        .chartYAxis {
            // con molti mesi il grafico parte dai più recenti (a destra): lì stanno anche i valori dell'asse
            AxisMarks(position: d.monthly.count > 6 ? .trailing : .leading, values: .automatic(desiredCount: 4)) { value in
                AxisGridLine()
                AxisValueLabel {
                    if let v = value.as(Double.self) { Text(EUR.whole(v)).font(.caption2) }
                }
            }
        }
        // tocco su un mese: dettaglio sopra il grafico (un secondo tocco lo toglie)
        .chartOverlay { proxy in
            GeometryReader { geo in
                Rectangle().fill(.clear).contentShape(Rectangle())
                    .onTapGesture { location in
                        guard let frame = proxy.plotFrame else { return }
                        let x = location.x - geo[frame].origin.x
                        if let m: String = proxy.value(atX: x) { pickedMonth = pickedMonth == m ? nil : m }
                    }
            }
        }
    }

    // MARK: Movimenti filtrati

    private func transactionsCard(_ d: StatsResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 4) {
                Text("Movimenti filtrati").font(.headline)
                Text("\(d.transactions.total) movimenti · entrate e uscite, senza trasferimenti")
                    .font(.caption).foregroundStyle(.secondary)
                    .padding(.bottom, 4)
                ForEach(items) { tx in
                    NavigationLink(value: TxRoute(id: tx.id)) { TransactionRow(tx: tx).contentShape(Rectangle()) }
                        .buttonStyle(.plain)
                    if tx.id != items.last?.id { Divider() }
                }
                if items.count < d.transactions.total {
                    Button {
                        Task { await loadMore() }
                    } label: {
                        if loadingMore { ProgressView() } else { Text("Mostra altri").frame(maxWidth: .infinity) }
                    }
                    .buttonStyle(.glass)
                    .padding(.top, 8)
                    .disabled(loadingMore)
                }
            }
        }
    }
}

/// Riga di un filtro: etichetta a sinistra, menu a destra.
private struct FilterRow<Content: View>: View {
    let label: String
    @ViewBuilder let content: Content

    var body: some View {
        HStack {
            Text(label).font(.subheadline).foregroundStyle(.secondary)
            Spacer()
            content.pickerStyle(.menu).labelsHidden()
        }
        .frame(minHeight: 32)
    }
}

/// Riquadro di un totale: in vetro, oppure colorato (uscite ambra, entrate verde acqua) come nella Panoramica.
private struct StatTile: View {
    let label: String
    let value: String
    let sub: String
    var background: LinearGradient? = nil

    var body: some View {
        let box = VStack(alignment: .leading, spacing: 3) {
            Text(label).font(.subheadline).opacity(background == nil ? 1 : 0.86)
                .foregroundStyle(background == nil ? AnyShapeStyle(.secondary) : AnyShapeStyle(.white))
                .lineLimit(1).minimumScaleFactor(0.8)
            Text(value).font(.title3.bold()).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
            Text(sub).font(.caption).opacity(background == nil ? 1 : 0.86)
                .foregroundStyle(background == nil ? AnyShapeStyle(.secondary) : AnyShapeStyle(.white))
                .lineLimit(2).multilineTextAlignment(.leading)
            Spacer(minLength: 0)
        }
        .padding()
        .frame(maxWidth: .infinity, minHeight: 104, alignment: .topLeading)
        .contentShape(Rectangle())
        return Group {
            if let background {
                box.foregroundStyle(.white).background(background, in: .rect(cornerRadius: 22))
            } else {
                box.glassEffect(.regular, in: .rect(cornerRadius: 22))
            }
        }
    }
}

/// Riga con nome, barra e importo (ripartizione per sottocategoria, top esercenti).
private struct StatBar: View {
    let name: String
    let note: String?
    let amount: Int
    let trailing: String
    let fraction: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(name).font(.callout).lineLimit(1).layoutPriority(1)
                if let note { Text(note).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                Spacer()
                Text(EUR.string(cents: amount)).font(.callout).monospacedDigit()
                Text(trailing).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                    .frame(width: 40, alignment: .trailing)
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color("AccentColor").opacity(0.16))
                    Capsule().fill(Color("AccentColor"))
                        .frame(width: max(3, geo.size.width * CGFloat(min(max(fraction, 0), 1))))
                }
            }
            .frame(height: 6)
        }
        .contentShape(Rectangle())
    }
}
