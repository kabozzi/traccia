import SwiftUI

/// Report: spesa per categoria mese per mese e contanti vs elettronico, come la pagina Report del sito.
struct ReportView: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.colorScheme) private var scheme
    @State private var month: String?
    @State private var months = 6
    @State private var tablePosition = ScrollPosition(edge: .leading)
    @State private var tableWidth: CGFloat = 0

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 14) {
                    controls
                    if let r = api.report {
                        trendCard(r)
                        splitCard(r)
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
        .navigationTitle("Report")
        .navigationBarTitleDisplayMode(.inline)
        .tracciaDestinations()
        .task { if api.report == nil { await reload() } }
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
