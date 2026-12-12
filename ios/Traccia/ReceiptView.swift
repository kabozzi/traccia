import PhotosUI
import SwiftUI
import Vision
import VisionKit

// Scontrino → spesa in contanti.
// La foto resta SUL TELEFONO: il testo viene riconosciuto qui (Vision), l'immagine non viene salvata e viene
// scartata subito dopo. Al server arriva solo il testo, e solo per ricavarne i dati della schermata di verifica.

// MARK: - Risposta del server (POST /api/v1/cash/receipt/parse)

struct ReceiptParse: Decodable {
    struct Warning: Decodable, Hashable {
        let code: String
        let message: String
    }

    struct Duplicate: Decodable, Identifiable, Hashable {
        let id: Int
        let account: String
        let description: String
        let amount_cents: Int
        let booking_date: String
    }

    var total_cents: Int?
    var date: String?               // YYYY-MM-DD
    var time: String?               // HH:MM
    var merchant: String?
    var merchant_is_person: Bool
    var vat: String?
    var city: String?
    var payment: String             // contanti | elettronico | misto | sconosciuto
    var cash_cents: Int?            // quota in contanti letta dallo scontrino (pagamento misto)
    var blocked: Bool
    var block_message: String?
    var needs_confirmation: Bool    // reso, annullo, non riscosso
    var warnings: [Warning]
    var duplicates: [Duplicate]
    var category: String?           // "Padre › Figlia"
    var category_source: String?    // regola | ai
    var category_how: String?
    var ai_note: String?
}

extension APIClient {
    /// Manda al server il SOLO testo riconosciuto e riceve i dati per la schermata di verifica. Non salva nulla.
    func parseReceipt(text: String) async -> (ReceiptParse?, String?) {
        await post(ReceiptParse.self, "/api/v1/cash/receipt/parse", ["text": text])
    }

    /// Salva la spesa in contanti confermata nella schermata di verifica (origine «scontrino»).
    func saveReceiptExpense(_ draft: ReceiptDraft) async -> String? {
        var receipt: [String: Any] = ["paid_with": draft.paidWith, "cash_confirmed": draft.cashConfirmed]
        if !draft.merchant.isEmpty { receipt["merchant"] = draft.merchant }
        if let vat = draft.vat { receipt["vat"] = vat }
        if let city = draft.city { receipt["city"] = city }
        if !draft.note.isEmpty { receipt["note"] = draft.note }
        var entry: [String: Any] = [
            "v": 1,
            "id": draft.entryId,                 // stesso id = stessa voce: un doppio tocco non la registra due volte
            "type": "expense",
            "amount": String(format: "%d,%02d", draft.cents / 100, draft.cents % 100),
            "description": draft.merchant.isEmpty ? "Scontrino" : draft.merchant,
            "occurred_at": ISO8601DateFormatter().string(from: draft.when),
            "source": "scontrino",
            "receipt": receipt,
        ]
        if !draft.category.isEmpty { entry["category"] = draft.category }
        let (res, err) = await post(CashEntryResponse.self, "/api/v1/cash/entries", entry)
        guard let res, res.ok else { return err ?? res?.summary ?? "Salvataggio non riuscito." }
        await refreshCash()
        await refreshOverview()
        return nil
    }
}

/// Ciò che viene salvato: mai la foto, mai il testo dello scontrino.
struct ReceiptDraft {
    let entryId: String
    var cents: Int
    var when: Date
    var merchant: String
    var category: String
    var note: String
    var paidWith: String
    var cashConfirmed: Bool
    var vat: String?
    var city: String?
}

// MARK: - Riconoscimento del testo sul telefono

enum ReceiptOCR {
    enum Source {
        case scan([CGImage])        // pagine dello scanner documenti (già dritte)
        case photo(Data)            // foto dalla galleria (l'orientamento è nei dati dell'immagine)
    }

    /// Testo dello scontrino, una riga per ogni riga stampata (etichetta e importo sulla stessa riga).
    static func text(from source: Source) async -> String {
        await Task.detached(priority: .userInitiated) {
            switch source {
            case .scan(let pages):
                return pages.map { lines(VNImageRequestHandler(cgImage: $0, options: [:])) }.joined(separator: "\n")
            case .photo(let data):
                return lines(VNImageRequestHandler(data: data, options: [:]))
            }
        }.value
    }

    private static func lines(_ handler: VNImageRequestHandler) -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["it-IT"]
        request.usesLanguageCorrection = true
        guard (try? handler.perform([request])) != nil, let found = request.results else { return "" }
        // Vision restituisce blocchi separati (descrizione a sinistra, prezzo a destra): si rimettono sulla stessa riga
        // quelli alla stessa altezza, da sinistra a destra.
        let items = found.compactMap { obs -> (box: CGRect, text: String)? in
            guard let best = obs.topCandidates(1).first else { return nil }
            return (obs.boundingBox, best.string)
        }.sorted { $0.box.midY > $1.box.midY }
        var rows: [[(box: CGRect, text: String)]] = []
        for item in items {
            if let last = rows.last, let ref = last.first,
               abs(ref.box.midY - item.box.midY) < max(ref.box.height, item.box.height) * 0.6 {
                rows[rows.count - 1].append(item)
            } else {
                rows.append([item])
            }
        }
        return rows.map { row in row.sorted { $0.box.minX < $1.box.minX }.map(\.text).joined(separator: "  ") }
            .joined(separator: "\n")
    }
}

/// Scanner documenti di iOS. Le pagine restano in memoria: non vengono salvate né in Foto né nell'app.
struct ReceiptScanner: UIViewControllerRepresentable {
    let onDone: ([CGImage]) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onDone: onDone) }

    func makeUIViewController(context: Context) -> VNDocumentCameraViewController {
        let vc = VNDocumentCameraViewController()
        vc.delegate = context.coordinator
        return vc
    }

    func updateUIViewController(_ vc: VNDocumentCameraViewController, context: Context) {}

    final class Coordinator: NSObject, VNDocumentCameraViewControllerDelegate {
        let onDone: ([CGImage]) -> Void
        init(onDone: @escaping ([CGImage]) -> Void) { self.onDone = onDone }

        func documentCameraViewController(_ controller: VNDocumentCameraViewController,
                                          didFinishWith scan: VNDocumentCameraScan) {
            onDone((0..<scan.pageCount).compactMap { scan.imageOfPage(at: $0).cgImage })
        }

        func documentCameraViewControllerDidCancel(_ controller: VNDocumentCameraViewController) { onDone([]) }

        func documentCameraViewController(_ controller: VNDocumentCameraViewController,
                                          didFailWithError error: Error) { onDone([]) }
    }
}

// MARK: - Scheda «Scontrino» in Contanti

struct ReceiptCard: View {
    @EnvironmentObject private var api: APIClient
    let categories: [CategoryItem]
    let onSaved: (String) -> Void

    @State private var showScanner = false
    @State private var picked: PhotosPickerItem?
    @State private var working: String?
    @State private var problem: String?
    @State private var parsed: ParsedReceipt?

    struct ParsedReceipt: Identifiable {
        let id = UUID()
        let data: ReceiptParse
    }

    var body: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Label("Scontrino", systemImage: "receipt")
                    .font(.headline)
                Text("Per le spese pagate in contanti. La foto resta sul telefono: al server va solo il testo letto.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                if let working {
                    HStack(spacing: 8) {
                        ProgressView()
                        Text(working).font(.callout)
                    }
                } else {
                    HStack(spacing: 10) {
                        if VNDocumentCameraViewController.isSupported {
                            Button {
                                showScanner = true
                            } label: {
                                Label("Fotografa", systemImage: "camera.viewfinder").frame(maxWidth: .infinity)
                            }
                            .buttonStyle(.glassProminent)
                        }
                        PhotosPicker(selection: $picked, matching: .images) {
                            Label("Galleria", systemImage: "photo.on.rectangle").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.glass)
                    }
                }
                if let problem {
                    Label(problem, systemImage: "exclamationmark.triangle")
                        .font(.callout)
                        .foregroundStyle(Palette.bad)
                }
            }
        }
        .fullScreenCover(isPresented: $showScanner) {
            ReceiptScanner { pages in
                showScanner = false
                if !pages.isEmpty { Task { await read(.scan(pages)) } }
            }
            .ignoresSafeArea()
        }
        .onChange(of: picked) { _, item in
            guard let item else { return }
            picked = nil
            Task {
                guard let data = try? await item.loadTransferable(type: Data.self) else {
                    problem = "Non riesco ad aprire la foto scelta."
                    return
                }
                await read(.photo(data))
            }
        }
        .sheet(item: $parsed) { p in
            ReceiptReviewView(parse: p.data, categories: categories) { draft in
                let err = await api.saveReceiptExpense(draft)
                if err == nil { onSaved("Spesa da scontrino salvata.") }
                return err
            }
        }
    }

    private func read(_ source: ReceiptOCR.Source) async {
        problem = nil
        working = "Leggo lo scontrino…"
        let text = await ReceiptOCR.text(from: source)      // l'immagine non serve più da qui in poi
        guard text.trimmingCharacters(in: .whitespacesAndNewlines).count >= 10 else {
            working = nil
            problem = "Non ho riconosciuto il testo. Riprova con più luce e lo scontrino ben disteso."
            return
        }
        working = "Controllo i dati…"
        let (data, err) = await api.parseReceipt(text: String(text.prefix(11000)))
        working = nil
        if let data { parsed = ParsedReceipt(data: data) } else { problem = err ?? "Lettura non riuscita." }
    }
}

// MARK: - Schermata di verifica

struct ReceiptReviewView: View {
    let parse: ReceiptParse
    let categories: [CategoryItem]
    /// Salva la spesa; ritorna il messaggio d'errore, nil se è andata bene.
    let save: (ReceiptDraft) async -> String?

    @Environment(\.dismiss) private var dismiss
    @State private var total: String
    @State private var cashShare: String
    @State private var when: Date
    @State private var merchant: String
    @State private var category: String
    @State private var note = ""
    @State private var paidCash = false          // «sconosciuto»: conferma di aver pagato in contanti
    @State private var checked = false           // reso / annullo / non riscosso: controllo esplicito
    @State private var notDuplicate = false
    @State private var saving = false
    @State private var error: String?
    private let entryId = "ios-sc-\(Int(Date().timeIntervalSince1970))-\(UUID().uuidString.prefix(8))"

    init(parse: ReceiptParse, categories: [CategoryItem], save: @escaping (ReceiptDraft) async -> String?) {
        self.parse = parse
        self.categories = categories
        self.save = save
        _total = State(initialValue: parse.total_cents.map(Self.amount) ?? "")
        _cashShare = State(initialValue: parse.cash_cents.map(Self.amount) ?? "")
        _when = State(initialValue: Self.date(parse.date, parse.time) ?? Date())
        _merchant = State(initialValue: parse.merchant ?? "")
        _category = State(initialValue: parse.category ?? "")
    }

    private static func amount(_ cents: Int) -> String { String(format: "%d,%02d", cents / 100, cents % 100) }

    private static func date(_ day: String?, _ time: String?) -> Date? {
        guard let day else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f.date(from: "\(day) \(time ?? "12:00")")
    }

    private var isMixed: Bool { parse.payment == "misto" }
    private var isUnknown: Bool { parse.payment == "sconosciuto" }

    /// Importo da registrare nei contanti: il totale, oppure la sola quota in contanti se il pagamento è misto.
    private var cents: Int? {
        guard let t = EUR.cents(from: total) else { return nil }
        guard isMixed else { return t }
        guard let share = EUR.cents(from: cashShare), share <= t else { return nil }
        return share
    }

    private var canSave: Bool {
        !parse.blocked && cents != nil && !saving
            && (!isUnknown || paidCash)
            && (!parse.needs_confirmation || checked)
            && (parse.duplicates.isEmpty || notDuplicate)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    PaymentBadge(payment: parse.payment)
                    if parse.blocked {
                        Text((parse.block_message ?? "Questo scontrino non va registrato nei contanti") + ".")
                            .font(.callout)
                    }
                }
                if !parse.blocked {
                    fields
                    checks
                    if let error {
                        Section { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(Palette.bad) }
                    }
                    Section {
                        Button {
                            Task { await doSave() }
                        } label: {
                            HStack {
                                if saving { ProgressView() }
                                Text(isMixed ? "Salva la quota in contanti" : "Salva").frame(maxWidth: .infinity)
                            }
                        }
                        .buttonStyle(.glassProminent)
                        .disabled(!canSave)
                    } footer: {
                        Text("Si salvano solo esercente, partita IVA, data, importo e categoria: mai la foto né il testo dello scontrino.")
                    }
                }
            }
            .navigationTitle("Verifica scontrino")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(parse.blocked ? "Chiudi" : "Annulla") { dismiss() }
                }
            }
        }
    }

    @ViewBuilder private var fields: some View {
        Section("Spesa") {
            LabeledContent("Totale") {
                TextField(parse.total_cents == nil ? "da inserire" : "0,00", text: $total)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
            }
            if parse.total_cents == nil {
                Label("Non ho letto il totale con sicurezza: inseriscilo tu.", systemImage: "pencil")
                    .font(.caption)
                    .foregroundStyle(Palette.warn)
            }
            if isMixed {
                LabeledContent("Quota in contanti") {
                    TextField("quanto in contanti?", text: $cashShare)
                        .keyboardType(.decimalPad)
                        .multilineTextAlignment(.trailing)
                        .monospacedDigit()
                }
                Text("Pagamento misto: nei contanti va solo la parte pagata in contanti. Il resto arriverà dalla banca.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            DatePicker("Data e ora", selection: $when, in: ...Date())
            if parse.date == nil {
                Text("Data non letta: ho messo adesso, correggila se serve.")
                    .font(.caption)
                    .foregroundStyle(Palette.warn)
            }
        }
        Section("Esercente e categoria") {
            TextField("Esercente", text: $merchant)
            if parse.merchant_is_person {
                Text("L'intestazione sembra il nome di una persona: non l'ho copiata. Scrivi tu il nome del negozio.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let vat = parse.vat {
                LabeledContent("Partita IVA", value: vat).font(.callout)
            }
            Picker("Categoria", selection: $category) {
                Text("Nessuna").tag("")
                ForEach(categories) { cat in
                    Text(cat.label).tag(cat.label)
                }
            }
            if let hint = categoryHint {
                Text(hint).font(.caption).foregroundStyle(.secondary)
            }
            TextField("Nota (facoltativa)", text: $note)
        }
    }

    private var categoryHint: String? {
        if parse.category_source == "regola", parse.category == category, !category.isEmpty {
            return "Negozio già noto (\(parse.category_how ?? "regola")): controlla e conferma."
        }
        if parse.category_source == "ai", parse.category == category, !category.isEmpty {
            return "Categoria proposta dall'AI: confermala o cambiala. Verrà ricordata per questo negozio solo se salvi."
        }
        return parse.ai_note
    }

    @ViewBuilder private var checks: some View {
        let alerts = parse.warnings.filter { $0.code != "totale" }
        if isUnknown || !alerts.isEmpty || !parse.duplicates.isEmpty {
            Section("Prima di salvare") {
                ForEach(alerts, id: \.self) { w in
                    Label(w.message, systemImage: "exclamationmark.triangle")
                        .font(.callout)
                        .foregroundStyle(Palette.warn)
                }
                if parse.needs_confirmation {
                    Toggle("Ho controllato: è una spesa da registrare", isOn: $checked)
                }
                if isUnknown {
                    Toggle("Hai pagato in contanti?", isOn: $paidCash)
                    Text("Sullo scontrino non c'è il metodo di pagamento. Se hai pagato con carta non salvare: la spesa arriverà dalla banca.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if !parse.duplicates.isEmpty {
                    Label("Possibile doppione: stesso importo nello stesso giorno", systemImage: "doc.on.doc")
                        .font(.callout)
                        .foregroundStyle(Palette.warn)
                    ForEach(parse.duplicates) { d in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(d.description).font(.callout).lineLimit(1)
                                Text("\(d.account) · \(EUR.dateLabel(d.booking_date))").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(EUR.string(cents: d.amount_cents)).monospacedDigit().font(.callout)
                        }
                    }
                    Toggle("Non è un doppione: registra comunque", isOn: $notDuplicate)
                }
            }
        }
    }

    private func doSave() async {
        guard let cents else { return }
        saving = true
        error = nil
        let err = await save(ReceiptDraft(
            entryId: entryId, cents: cents, when: when,
            merchant: merchant.trimmingCharacters(in: .whitespaces), category: category,
            note: note.trimmingCharacters(in: .whitespaces), paidWith: parse.payment,
            cashConfirmed: isUnknown ? paidCash : true, vat: parse.vat, city: parse.city))
        saving = false
        if let err { error = err } else { dismiss() }
    }
}

/// Badge del metodo di pagamento letto dallo scontrino.
struct PaymentBadge: View {
    let payment: String

    private var look: (text: String, icon: String, color: Color) {
        switch payment {
        case "contanti": return ("Pagato in contanti", "banknote", Palette.ok)
        case "elettronico": return ("Pagamento elettronico: non va nei contanti", "creditcard", Palette.bad)
        case "misto": return ("Pagamento misto: contanti e carta", "banknote", Palette.warn)
        default: return ("Metodo di pagamento non indicato", "questionmark.circle", Palette.warn)
        }
    }

    var body: some View {
        Label(look.text, systemImage: look.icon)
            .font(.headline)
            .foregroundStyle(look.color)
            .padding(.vertical, 4)
            .accessibilityLabel("Metodo di pagamento: \(look.text)")
    }
}

// MARK: - Anteprime (dati finti)

extension ReceiptParse {
    /// Scontrino INVENTATO per le anteprime: negozio e partita IVA non esistono.
    static func sample(payment: String, total: Int? = 883, cash: Int? = nil, blocked: Bool = false,
                       category: String? = "Spesa alimentare › Supermercato", source: String? = "regola",
                       warnings: [Warning] = [], duplicates: [Duplicate] = []) -> ReceiptParse {
        ReceiptParse(
            total_cents: total, date: "2026-11-12", time: "18:45", merchant: "Supermercati Finti",
            merchant_is_person: false, vat: "01234560017", city: "Milano", payment: payment, cash_cents: cash,
            blocked: blocked,
            block_message: blocked ? "Questo scontrino risulta pagato con carta o pagamento elettronico: la spesa arriverà dalla banca, non va registrata nei contanti" : nil,
            needs_confirmation: false, warnings: warnings, duplicates: duplicates, category: category,
            category_source: category == nil ? nil : source, category_how: source == "regola" ? "partita IVA" : "proposta dell'AI",
            ai_note: nil)
    }
}

private let previewCategories = [
    CategoryItem(id: 1, label: "Spesa alimentare › Supermercato", group: "Spesa alimentare", is_parent: nil),
    CategoryItem(id: 2, label: "Bar e ristoranti › Bar e caffè", group: "Bar e ristoranti", is_parent: nil),
    CategoryItem(id: 3, label: "Salute › Farmacia", group: "Salute", is_parent: nil),
]

#Preview("Contanti") {
    ReceiptReviewView(parse: .sample(payment: "contanti"), categories: previewCategories) { _ in nil }
}

#Preview("Elettronico (bloccato)") {
    ReceiptReviewView(parse: .sample(payment: "elettronico", blocked: true), categories: previewCategories) { _ in nil }
}

#Preview("Misto") {
    ReceiptReviewView(parse: .sample(payment: "misto", total: 3000, cash: 1000, source: "ai"),
                      categories: previewCategories) { _ in nil }
}

#Preview("Sconosciuto, con doppione") {
    ReceiptReviewView(
        parse: .sample(payment: "sconosciuto", total: nil, category: nil,
                       warnings: [.init(code: "totale", message: "Non ho letto il totale con sicurezza: inseriscilo tu.")],
                       duplicates: [.init(id: 1, account: "Contanti", description: "Spesa finta", amount_cents: -883,
                                          booking_date: "2026-11-12")]),
        categories: previewCategories) { _ in nil }
}
