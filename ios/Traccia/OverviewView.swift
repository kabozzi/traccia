import Charts
import SwiftUI

/// Panoramica: gli stessi riquadri e grafici della Panoramica del sito
/// (dati da `GET /api/v1/overview`, calcolati dal server con le stesse funzioni).
struct OverviewView: View {
    @EnvironmentObject private var api: APIClient
    @State private var month: String?
    @State private var selectedMonth: String?      // etichetta del mese toccato nel grafico
    @State private var showTable = false
    @State private var showForecastCalc = false

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(spacing: 14) {
                        monthPicker
                        if let o = api.overview {
                            syncLine(o)
                            heroTile(o)
                            incomeExpenseTiles(o)
                            savingsAndForecast(o)
                            cardAndReview(o)
                            monthsChart(o).id("chart")
                            categoriesCard(o).id("categories")
                            donutCard(o).id("donut")
                        } else if api.isLoading {
                            ProgressView("Caricamento…")
                                .padding(.top, 40)
                        } else if let error = api.errorMessage {
                            ErrorBanner(message: error)
                        }
                        Color.clear.frame(height: 8).id("bottom")
                    }
                    .padding()
                }
                .refreshable {
                    await api.refreshOverview(month: month)
                    await api.refreshCash()
                }
                #if DEBUG
                .task(id: api.overview?.month) { await debugScroll(proxy) }
                #endif
            }
        }
        .navigationTitle("Panoramica")
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(for: TxFilter.self) { FilteredTransactionsView(filter: $0) }
        .task {
            if api.overview == nil {
                await api.refreshOverview(month: month)
            }
        }
    }

    // MARK: - Mese

    private var monthPicker: some View {
        HStack {
            Button { shiftMonth(-1) } label: {
                Label("Mese precedente", systemImage: "chevron.left")
                    .labelStyle(.iconOnly)
            }
            .buttonStyle(.glass)
            Spacer()
            VStack(spacing: 0) {
                Text(EUR.monthLabel(api.overview?.month ?? month ?? ""))
                    .font(.headline)
                Text(api.overview?.account?.name ?? "tutti i conti")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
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
        selectedMonth = nil
        Task { await api.refreshOverview(month: month) }
    }

    // MARK: - Stato della banca

    @ViewBuilder
    private func syncLine(_ o: OverviewResponse) -> some View {
        if let s = o.sync {
            VStack(alignment: .leading, spacing: 2) {
                Group {
                    if let last = EUR.dayAndTime(s.last_ok) {
                        Text("Banca aggiornata il ") + Text("\(last.day) alle \(last.time)").bold()
                    } else {
                        Text("Banca non ancora sincronizzata")
                    }
                }
                if let next = EUR.dayAndTime(s.next) {
                    Text("prossimo aggiornamento \(s.next_is_today ? "oggi" : "domani") alle \(next.time)")
                }
                if let e = s.error, let at = EUR.dayAndTime(e.at) {
                    Text("⚠ tentativo delle \(at.time) non riuscito: \(e.reason)")
                        .foregroundStyle(Palette.warn)
                }
            }
            .font(.footnote)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: - Riquadri

    private func heroTile(_ o: OverviewResponse) -> some View {
        ColorTile(background: Palette.tileAccent) {
            if let a = o.account {
                let isCard = o.is_card ?? false
                Text("\(isCard || a.available_cents == nil ? "Saldo" : "Disponibile") \(a.name)")
                    .font(.subheadline)
                    .opacity(0.86)
                Text(EUR.string(cents: a.shown_cents))
                    .font(.system(size: 34, weight: .bold, design: .rounded))
                    .monospacedDigit()
                Text(heroSubtitle(a))
                    .font(.footnote)
                    .opacity(0.86)
            } else {
                Text("Disponibile totale")
                    .font(.subheadline)
                    .opacity(0.86)
                Text(EUR.string(cents: o.total_cents))
                    .font(.system(size: 34, weight: .bold, design: .rounded))
                    .monospacedDigit()
                Text(o.accounts.filter { $0.in_total ?? true }
                    .map { "\($0.name) \(EUR.string(cents: $0.shown_cents))" }.joined(separator: " · "))
                    .font(.footnote)
                    .opacity(0.86)
            }
        }
    }

    /// «contabile 3.877,04 € · in attesa -411,00 € · banca al 09/12/2026», come sul sito.
    private func heroSubtitle(_ a: Account) -> String {
        if a.available_cents != nil {
            var parts = ["contabile \(EUR.string(cents: a.balance_cents))"]
            if let p = a.pending_cents, p != 0 { parts.append("in attesa \(EUR.signed(cents: p))") }
            if let d = a.available_as_of { parts.append("banca al \(EUR.dateLabel(d))") }
            return parts.joined(separator: " · ")
        }
        var parts: [String] = []
        if let iban = a.iban_masked { parts.append(iban) }
        if let d = a.bank_balance_as_of { parts.append("banca al \(EUR.dateLabel(d))") }
        return parts.joined(separator: " · ")
    }

    private func incomeExpenseTiles(_ o: OverviewResponse) -> some View {
        HStack(spacing: 12) {
            NavigationLink(value: TxFilter(title: "Entrate \(EUR.monthShort(o.month))", month: o.month,
                                           direction: "in", accountId: o.account?.id)) {
                ColorTile(background: Palette.tileIn) {
                    Text("Entrate \(EUR.monthShort(o.month))").font(.subheadline).opacity(0.86)
                    Text(EUR.string(cents: o.income_cents)).font(.title3.bold()).monospacedDigit()
                        .lineLimit(1).minimumScaleFactor(0.7)
                    DeltaLine(pct: o.income_delta_pct, goodWhenUp: true, prevCents: o.prev_income_cents)
                }
            }
            NavigationLink(value: TxFilter(title: "Uscite \(EUR.monthShort(o.month))", month: o.month,
                                           direction: "out", accountId: o.account?.id)) {
                ColorTile(background: Palette.tileOut) {
                    Text("Uscite \(EUR.monthShort(o.month))").font(.subheadline).opacity(0.86)
                    Text(EUR.string(cents: o.expense_cents)).font(.title3.bold()).monospacedDigit()
                        .lineLimit(1).minimumScaleFactor(0.7)
                    DeltaLine(pct: o.expense_delta_pct, goodWhenUp: false, prevCents: o.prev_expense_cents)
                }
            }
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func savingsAndForecast(_ o: OverviewResponse) -> some View {
        if !(o.is_card ?? false) {
            GlassCard {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Risparmio del mese").font(.subheadline).foregroundStyle(.secondary)
                    Text(EUR.signed(cents: o.net_cents)).font(.title2.bold()).monospacedDigit()
                    Text("entrate meno uscite, senza trasferimenti").font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
        if let f = o.forecast {
            GlassCard {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Previsione fine mese").font(.subheadline).foregroundStyle(.secondary)
                    Text(EUR.string(cents: f.projected_cents)).font(.title2.bold()).monospacedDigit()
                    HStack(spacing: 4) {
                        Text("tra \(f.days_left) giorni ·")
                        if let url = api.webURL("/ricorrenze") {
                            Link("ricorrenze", destination: url)
                        }
                    }
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    DisclosureGroup("come è calcolata", isExpanded: $showForecastCalc) {
                        VStack(spacing: 6) {
                            CalcRow(label: "Saldo di oggi", value: EUR.string(cents: f.balance_cents))
                            CalcRow(label: "Ricorrenze in arrivo", value: EUR.signed(cents: f.recurring_cents))
                            CalcRow(label: "Bollette", value: EUR.string(cents: f.bills_cents))
                            CalcRow(label: "Spese variabili stimate", value: EUR.string(cents: f.variable_cents))
                            if f.card_cents != 0 {
                                CalcRow(label: "Addebito carta", value: EUR.string(cents: f.card_cents))
                            }
                            Text("\(EUR.string(cents: f.daily_variable_cents)) al giorno, escluse le spese singole oltre 300 €.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .padding(.top, 6)
                    }
                    .font(.footnote)
                    .padding(.top, 4)
                }
            }
        }
    }

    @ViewBuilder
    private func cardAndReview(_ o: OverviewResponse) -> some View {
        if let c = o.card_due {
            let isCard = o.is_card ?? false
            let target = c.estimate
                ? TxFilter(title: "Addebiti carta", month: nil, categoryId: c.category_id, accountId: c.account_id)
                : TxFilter(title: c.card, month: c.cycle_month, accountId: c.card_id)
            NavigationLink(value: target) {
                GlassCard {
                    VStack(alignment: .leading, spacing: 3) {
                        Text((isCard ? "Da addebitare" : "Carta in addebito") + (c.estimate ? " · stima" : ""))
                            .font(.subheadline).foregroundStyle(.secondary)
                        Text(EUR.string(cents: c.total_cents)).font(.title2.bold()).monospacedDigit()
                        Text(cardSubtitle(c, isCard: isCard) + " →").font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            .buttonStyle(.plain)
        }
        if let url = api.webURL("/da-rivedere") {
            Link(destination: url) {
                GlassCard {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Da rivedere").font(.subheadline).foregroundStyle(.secondary)
                        Text("\(o.review_count)").font(.title2.bold()).monospacedDigit().foregroundStyle(.primary)
                        Text("movimenti da confermare →").font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            .buttonStyle(.plain)
        }
    }

    private func cardSubtitle(_ c: CardDue, isCard: Bool) -> String {
        let lead = isCard ? "acquisti non ancora addebitati" : (c.estimate ? "media ultimi estratti" : c.card)
        let d = c.debit_date
        let when = c.late ? "addebito atteso a giorni"
                          : "il \(d.dropFirst(8).prefix(2))/\(d.dropFirst(5).prefix(2))"
        return "\(lead) · \(when)\(c.count > 1 ? " e oltre" : "")"
    }

    // MARK: - Entrate e uscite, ultimi 6 mesi

    private func monthsChart(_ o: OverviewResponse) -> some View {
        let months = Array(o.months.suffix(6))
        let picked = months.first { EUR.monthShort($0.month) == selectedMonth }
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("Entrate e uscite, ultimi 6 mesi")
                    .font(.headline)
                HStack(spacing: 14) {
                    LegendDot(color: Color("Entrate"), label: "Entrate")
                    LegendDot(color: Color("Uscite"), label: "Uscite")
                }
                // dettaglio del mese toccato: entrate, uscite e netto
                Group {
                    if let m = picked {
                        HStack(spacing: 10) {
                            Text(EUR.monthShort(m.month)).bold()
                            Text(EUR.string(cents: m.income_cents)).foregroundStyle(Color("Entrate"))
                            Text(EUR.string(cents: m.expense_cents)).foregroundStyle(Color("Uscite"))
                            Text("netto \(EUR.signed(cents: m.net))")
                        }
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.7)
                    } else {
                        Text("Tocca un mese per vedere entrate, uscite e netto.")
                            .foregroundStyle(.secondary)
                    }
                }
                .font(.footnote)
                .frame(height: 18, alignment: .leading)

                Chart {
                    ForEach(months) { m in
                        BarMark(x: .value("Mese", EUR.monthShort(m.month)),
                                y: .value("Importo", Double(m.income_cents) / 100),
                                width: .ratio(0.86))
                            .foregroundStyle(Color("Entrate"))
                            .position(by: .value("Tipo", "Entrate"))
                            .cornerRadius(3)
                            .opacity(picked == nil || picked?.month == m.month ? 1 : 0.45)
                        BarMark(x: .value("Mese", EUR.monthShort(m.month)),
                                y: .value("Importo", Double(m.expense_cents) / 100),
                                width: .ratio(0.86))
                            .foregroundStyle(Color("Uscite"))
                            .position(by: .value("Tipo", "Uscite"))
                            .cornerRadius(3)
                            .opacity(picked == nil || picked?.month == m.month ? 1 : 0.45)
                    }
                }
                .chartLegend(.hidden)
                .chartXSelection(value: $selectedMonth)
                .chartXAxis {
                    AxisMarks { _ in
                        AxisValueLabel().font(.caption2)
                    }
                }
                .chartYAxis {
                    AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { value in
                        AxisGridLine()
                        AxisValueLabel {
                            if let v = value.as(Double.self) {
                                Text(EUR.whole(v))
                                    .font(.caption2)
                            }
                        }
                    }
                }
                .frame(height: 210)

                DisclosureGroup("Tabella", isExpanded: $showTable) {
                    VStack(spacing: 6) {
                        HStack {
                            Text("Mese").frame(maxWidth: .infinity, alignment: .leading)
                            Text("Entrate").frame(width: 84, alignment: .trailing)
                            Text("Uscite").frame(width: 84, alignment: .trailing)
                            Text("Saldo").frame(width: 88, alignment: .trailing)
                        }
                        .foregroundStyle(.secondary)
                        ForEach(o.months.reversed()) { m in
                            HStack {
                                Text(EUR.monthShort(m.month)).frame(maxWidth: .infinity, alignment: .leading)
                                Text(EUR.string(cents: m.income_cents)).frame(width: 84, alignment: .trailing)
                                Text(EUR.string(cents: m.expense_cents)).frame(width: 84, alignment: .trailing)
                                Text(EUR.signed(cents: m.net)).frame(width: 88, alignment: .trailing)
                            }
                            .lineLimit(1)
                            .minimumScaleFactor(0.7)
                        }
                    }
                    .font(.caption)
                    .monospacedDigit()
                    .padding(.top, 6)
                }
                .font(.footnote)
            }
        }
    }

    // MARK: - Spesa per categoria

    private func categoriesCard(_ o: OverviewResponse) -> some View {
        let maxCents = max(o.categories.map(\.amount_cents).max() ?? 1, 1)
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Spesa per categoria · \(EUR.monthShort(o.month))")
                        .font(.headline)
                    Spacer()
                    NavigationLink("vedi movimenti",
                                   value: TxFilter(title: "Movimenti \(EUR.monthShort(o.month))", month: o.month,
                                                   accountId: o.account?.id))
                        .font(.footnote)
                }
                if o.categories.isEmpty {
                    Text("Nessuna spesa in questo mese.")
                        .foregroundStyle(.secondary)
                } else {
                    HStack {
                        Text("Categoria").frame(maxWidth: .infinity, alignment: .leading)
                        Text("Speso").frame(width: 92, alignment: .trailing)
                        Text("vs \(EUR.monthShort(o.prev_month ?? ""))").frame(width: 62, alignment: .trailing)
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }
                ForEach(o.categories) { cat in
                    NavigationLink(value: TxFilter(title: cat.name, month: o.month, categoryId: cat.category_id,
                                                   direction: "out", accountId: o.account?.id)) {
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 6) {
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(Palette.category(slot: cat.color_slot))
                                    .frame(width: 10, height: 10)
                                Text(cat.name).lineLimit(1)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                Text(EUR.string(cents: cat.amount_cents))
                                    .monospacedDigit()
                                    .frame(width: 92, alignment: .trailing)
                                CategoryDelta(pct: cat.delta_pct)
                                    .frame(width: 62, alignment: .trailing)
                            }
                            .font(.callout)
                            GeometryReader { geo in
                                ZStack(alignment: .leading) {
                                    Capsule().fill(.quaternary)
                                    Capsule().fill(Palette.category(slot: cat.color_slot))
                                        .frame(width: max(3, geo.size.width * CGFloat(cat.amount_cents) / CGFloat(maxCents)))
                                }
                            }
                            .frame(height: 7)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Apre i movimenti di \(cat.name) del mese")
                }
            }
        }
    }

    @ViewBuilder
    private func donutCard(_ o: OverviewResponse) -> some View {
        if let slices = o.donut, !slices.isEmpty {
            GlassCard {
                VStack(spacing: 12) {
                    Chart(slices) { s in
                        SectorMark(angle: .value("Speso", s.amount_cents),
                                   innerRadius: .ratio(0.64), angularInset: 1.5)
                            .foregroundStyle(Palette.category(slot: s.color_slot))
                            .cornerRadius(3)
                    }
                    .chartLegend(.hidden)
                    .frame(height: 190)
                    .chartBackground { chart in
                        GeometryReader { geo in
                            if let anchor = chart.plotFrame {
                                let frame = geo[anchor]
                                VStack(spacing: 0) {
                                    Text("Uscite \(EUR.monthShort(o.month))")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    Text(EUR.string(cents: o.expense_cents))
                                        .font(.headline)
                                        .monospacedDigit()
                                }
                                .position(x: frame.midX, y: frame.midY)
                            }
                        }
                    }
                    VStack(spacing: 7) {
                        ForEach(slices) { s in
                            let row = HStack(spacing: 6) {
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(Palette.category(slot: s.color_slot))
                                    .frame(width: 10, height: 10)
                                Text(s.label).lineLimit(1)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                Text(EUR.string(cents: s.amount_cents)).monospacedDigit()
                                Text("\(s.pct)%").monospacedDigit().bold()
                                    .frame(width: 44, alignment: .trailing)
                            }
                            .font(.footnote)
                            .contentShape(Rectangle())
                            NavigationLink(value: TxFilter(title: s.label, month: o.month, categoryId: s.category_id,
                                                           direction: "out", accountId: o.account?.id)) { row }
                                .buttonStyle(.plain)
                        }
                    }
                }
            }
        }
    }

    #if DEBUG
    /// Solo per le prove nel simulatore: porta la pagina su una sezione (variabili d'ambiente al lancio).
    private func debugScroll(_ proxy: ScrollViewProxy) async {
        let env = APIClient.debugEnv
        guard api.overview != nil else { return }
        if env["TRACCIA_DEBUG_EXPAND"] == "1" { showTable = true; showForecastCalc = true }
        if env["TRACCIA_DEBUG_SELECT"] == "1", let last = api.overview?.months.last {
            selectedMonth = EUR.monthShort(last.month)
        }
        guard let target = env["TRACCIA_DEBUG_SCROLL"], !target.isEmpty else { return }
        try? await Task.sleep(for: .milliseconds(900))
        proxy.scrollTo(target, anchor: target == "bottom" ? .bottom : .top)
    }
    #endif
}

// MARK: - Pezzi della Panoramica

/// Riquadro colorato (Disponibile, Entrate, Uscite): sfumatura piena e testo bianco, come sul sito.
private struct ColorTile<Content: View>: View {
    let background: LinearGradient
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 3) { content }
            .foregroundStyle(.white)
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(background, in: .rect(cornerRadius: 22))
            .shadow(color: .black.opacity(0.14), radius: 8, y: 3)
    }
}

/// «+18% · mese prec. 2.466,00 €»: pastiglia bianca, verde se l'andamento è buono e rosso se è cattivo.
private struct DeltaLine: View {
    let pct: Int?
    let goodWhenUp: Bool
    let prevCents: Int

    var body: some View {
        HStack(spacing: 5) {
            if let pct {
                Text("\(pct > 0 ? "+" : "")\(pct)%")
                    .font(.caption.bold())
                    .foregroundStyle(pct == 0 ? Color(white: 0.2)
                                     : ((pct > 0) == goodWhenUp ? Color(red: 0.08, green: 0.50, blue: 0.24)
                                                                : Color(red: 0.73, green: 0.11, blue: 0.11)))
                    .padding(.horizontal, 5)
                    .background(.white, in: .rect(cornerRadius: 4))
            }
            Text("mese prec. \(EUR.string(cents: prevCents))")
                .font(.caption)
                .opacity(0.86)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
    }
}

/// Variazione di una categoria sul mese precedente: rossa oltre +20%, verde sotto −20%, «nuovo» se prima era zero.
private struct CategoryDelta: View {
    let pct: Int?

    var body: some View {
        if let pct {
            Text("\(pct > 0 ? "+" : "")\(pct)%")
                .font(.caption)
                .monospacedDigit()
                .foregroundStyle(pct > 20 ? AnyShapeStyle(Palette.bad)
                                 : pct < -20 ? AnyShapeStyle(Palette.ok) : AnyShapeStyle(.secondary))
        } else {
            Text("nuovo").font(.caption).foregroundStyle(.secondary)
        }
    }
}

private struct LegendDot: View {
    let color: Color
    let label: String

    var body: some View {
        HStack(spacing: 5) {
            RoundedRectangle(cornerRadius: 2).fill(color).frame(width: 10, height: 10)
            Text(label).font(.caption).foregroundStyle(.secondary)
        }
    }
}

private struct CalcRow: View {
    let label: String
    let value: String

    var body: some View {
        HStack {
            Text(label).foregroundStyle(.secondary)
            Spacer()
            Text(value).monospacedDigit()
        }
        .font(.footnote)
    }
}
