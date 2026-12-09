import SwiftUI

/// Banca: stato del collegamento, scadenza del consenso, conti e «Sincronizza ora», come la pagina Banca del sito.
/// Il rinnovo del consenso passa dal sito della banca, quindi si apre nel browser.
struct BankView: View {
    @EnvironmentObject private var api: APIClient
    @State private var syncing = false
    @State private var message: String?
    @State private var failed = false

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 14) {
                    if let b = api.bank {
                        if !b.configured {
                            ErrorBanner(message: "Il collegamento alla banca non è configurato sul server.")
                        } else if b.connections.isEmpty {
                            GlassCard {
                                VStack(alignment: .leading, spacing: 8) {
                                    Text("Nessuna banca collegata.")
                                    if let url = api.webURL("/banca") {
                                        Link("Collega la banca dal sito ↗", destination: url)
                                    }
                                }
                            }
                        }
                        if let message {
                            Label(message, systemImage: failed ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                                .font(.callout)
                                .foregroundStyle(failed ? Palette.bad : Palette.ok)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        ForEach(b.connections) { connectionCard($0) }
                        if !b.runs.isEmpty { runsCard(b.runs) }
                    } else if let error = api.errorMessage {
                        ErrorBanner(message: error)
                    } else {
                        ProgressView("Caricamento…").padding(.top, 40)
                    }
                }
                .padding()
            }
            .refreshable { await api.refreshBank() }
        }
        .navigationTitle("Banca")
        .navigationBarTitleDisplayMode(.inline)
        .task { await api.refreshBank() }
    }

    private func connectionCard(_ c: BankConnection) -> some View {
        let warn = c.status == "active" && (c.days_left ?? 99) <= 7
        return GlassCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Text(c.name).font(.headline)
                    Spacer()
                    Text(c.status_label)
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 9).padding(.vertical, 3)
                        .foregroundStyle(c.status != "active" ? Palette.bad : warn ? Palette.warn : Palette.ok)
                        .background((c.status != "active" ? Palette.bad : warn ? Palette.warn : Palette.ok).opacity(0.14), in: .capsule)
                }
                if c.mode == "enrich" {
                    Text("Usato solo per dare il nome agli addebiti «\(c.name)» sul conto")
                        .font(.caption).foregroundStyle(.secondary)
                }
                BankFact(label: "Consenso valido fino al",
                         value: (c.valid_until.map { EUR.dateLabel($0) } ?? "—") + (c.days_left.map { " · \($0) giorni" } ?? ""),
                         highlight: warn || c.status != "active")
                BankFact(label: "Ultima sincronizzazione",
                         value: EUR.dayAndTime(c.last_sync).map { "\($0.day) alle \($0.time)" } ?? "mai")
                if c.mode == "enrich" {
                    BankFact(label: "Addebiti rinominati", value: "\(c.enriched) su \(c.enrich_total) pagamenti letti")
                } else {
                    BankFact(label: "Movimenti coperti fino al", value: c.covered_until.map { EUR.dateLabel($0) } ?? "—")
                }
                if let e = c.last_error {
                    Text("Ultimo errore: \(e)").font(.footnote).foregroundStyle(Palette.bad)
                }
                if c.history_pending {
                    Text("Lo storico completo è ancora da scaricare (una sola volta): si fa dal sito.")
                        .font(.footnote).foregroundStyle(Palette.warn)
                }
                Divider()
                ForEach(c.accounts) { a in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(a.name + (a.label.map { " · \($0)" } ?? "")).font(.callout)
                            Spacer()
                            Text(a.enabled ? "sincronizzato" : "non sincronizzato")
                                .font(.caption).foregroundStyle(a.enabled ? AnyShapeStyle(.secondary) : AnyShapeStyle(.tertiary))
                        }
                        if let q = a.quota {
                            Text("Richieste alla banca: \(q.used) di \(q.quota) oggi"
                                 + (q.exhausted && q.free_at != nil ? " · libera dalle \(q.free_at!)" : "")
                                 + (q.last_limit.map { " · ultimo blocco: \($0)" } ?? ""))
                                .font(.caption)
                                .foregroundStyle(q.exhausted ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.secondary))
                        }
                    }
                }
                Divider()
                HStack(spacing: 10) {
                    if c.can_sync {
                        Button {
                            Task { await sync() }
                        } label: {
                            if syncing { ProgressView().controlSize(.small) } else { Text("Sincronizza ora") }
                        }
                        .buttonStyle(.glassProminent)
                        .disabled(syncing)
                    }
                    if let url = api.webURL(c.renew_path) {
                        Link("Rinnova consenso ↗", destination: url).font(.callout)
                    }
                }
                Text("La banca permette 4 accessi automatici al giorno per conto; le sincronizzazioni chieste da te non dovrebbero contare. Il rinnovo del consenso e l'attivazione dei conti si fanno dal sito.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func runsCard(_ runs: [BankRun]) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("Ultime sincronizzazioni").font(.headline)
                ForEach(Array(runs.enumerated()), id: \.offset) { _, r in
                    HStack(alignment: .firstTextBaseline) {
                        Text(EUR.dayAndTime(r.started).map { "\($0.day) \($0.time)" } ?? "—").monospacedDigit()
                        Text(r.kind == "manual" ? "manuale" : r.kind == "history" ? "storico" : "automatica")
                            .foregroundStyle(.secondary)
                        Spacer()
                        if let e = r.error {
                            Text(e).foregroundStyle(Palette.warn).multilineTextAlignment(.trailing)
                        } else {
                            Text("\(r.tx_new) nuovi").monospacedDigit()
                        }
                    }
                    .font(.footnote)
                }
            }
        }
    }

    private func sync() async {
        syncing = true
        message = nil
        let res = await api.syncBank()
        syncing = false
        failed = !(res?.ok ?? false)
        message = res?.message ?? api.errorMessage ?? "Sincronizzazione non riuscita."
    }
}

private struct BankFact: View {
    let label: String
    let value: String
    var highlight = false

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(label).foregroundStyle(.secondary)
            Spacer(minLength: 12)
            Text(value).multilineTextAlignment(.trailing)
                .foregroundStyle(highlight ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.primary))
        }
        .font(.callout)
    }
}
