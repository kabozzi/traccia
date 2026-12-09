import SwiftUI

/// Traccia — app iOS nativa (MVP 1: Panoramica, Movimenti, Contanti).
/// iOS 26, SwiftUI + Liquid Glass. Niente WebView: ogni schermata parla
/// con l'API JSON v1 del server (vedi docs/api-v1.md).
@main
struct TracciaApp: App {
    @StateObject private var api = APIClient()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(api)
        }
    }
}

/// Tema dell'app: come il telefono, sempre chiaro o sempre scuro (come «Tema» nelle impostazioni del sito).
enum AppTheme: String, CaseIterable, Identifiable {
    case system, light, dark
    var id: String { rawValue }
    var label: String {
        switch self {
        case .system: return "Sistema"
        case .light: return "Chiaro"
        case .dark: return "Scuro"
        }
    }
    var scheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

struct ContentView: View {
    @EnvironmentObject private var api: APIClient
    @AppStorage("theme") private var theme = AppTheme.system.rawValue

    var body: some View {
        Group {
            if api.isAuthenticated {
                MainTabs()
            } else {
                LoginView()
            }
        }
        .tint(Color("AccentColor"))
        .preferredColorScheme((AppTheme(rawValue: theme) ?? .system).scheme)
    }
}

struct MainTabs: View {
    @EnvironmentObject private var api: APIClient
    @State private var showSettings = false
    @State private var tab = MainTabs.initialTab
    @State private var movementsPath = NavigationPath()

    var body: some View {
        // Ogni scheda ha la sua pila di navigazione: selettore del conto, ingranaggio e pagine di dettaglio.
        TabView(selection: $tab) {
            Tab("Panoramica", systemImage: "square.grid.2x2", value: 0) {
                NavigationStack { OverviewView().toolbar { chrome } }
            }
            Tab("Movimenti", systemImage: "receipt", value: 1) {
                NavigationStack(path: $movementsPath) { TransactionsView().toolbar { chrome } }
            }
            Tab("Contanti", systemImage: "banknote", value: 2) {
                NavigationStack { CashView().toolbar { chrome } }
            }
            Tab("Budget", systemImage: "chart.bar.doc.horizontal", value: 3) {
                NavigationStack { BudgetView().toolbar { chrome } }
            }
            Tab("Report", systemImage: "chart.bar", value: 4) {
                NavigationStack { ReportView().toolbar { chrome } }
            }
        }
        .sheet(isPresented: $showSettings) {
            SettingsSheet()
                .environmentObject(api)
        }
        #if DEBUG
        .task {
            let env = APIClient.debugEnv
            if env["TRACCIA_DEBUG_SHEET"] == "settings" {
                try? await Task.sleep(for: .seconds(5))
                showSettings = true
            }
            if let id = env["TRACCIA_DEBUG_TX"].flatMap(Int.init) {
                tab = 1
                try? await Task.sleep(for: .seconds(4))
                movementsPath.append(TxRoute(id: id))
            }
        }
        #endif
    }

    private static var initialTab: Int {
        #if DEBUG
        if let t = APIClient.debugEnv["TRACCIA_DEBUG_TAB"].flatMap(Int.init) { return t }
        #endif
        return 0
    }

    /// Nome del conto mostrato nel selettore.
    private var accountLabel: String {
        if api.selectedAccount == "all" { return "Tutti i conti" }
        if let id = api.selectedAccount.flatMap(Int.init), let a = api.accounts.first(where: { $0.id == id }) { return a.name }
        return api.overview?.account?.name ?? "Conto"
    }

    @ToolbarContentBuilder
    private var chrome: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            Menu {
                ForEach(api.accounts) { a in
                    Button {
                        Task { await api.selectAccount(String(a.id)) }
                    } label: {
                        if accountLabel == a.name { Label(a.name, systemImage: "checkmark") } else { Text(a.name) }
                    }
                }
                Divider()
                Button {
                    Task { await api.selectAccount("all") }
                } label: {
                    if api.selectedAccount == "all" { Label("Tutti i conti", systemImage: "checkmark") } else { Text("Tutti i conti") }
                }
            } label: {
                HStack(spacing: 4) {
                    Text(accountLabel).lineLimit(1)
                    Image(systemName: "chevron.down").font(.caption2)
                }
                .font(.subheadline.weight(.semibold))
            }
            .accessibilityLabel("Conto: \(accountLabel)")
        }
        ToolbarItem(placement: .topBarTrailing) {
            Button("Impostazioni", systemImage: "gearshape") { showSettings = true }
        }
    }
}

struct SettingsSheet: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    @AppStorage("theme") private var theme = AppTheme.system.rawValue
    @State private var serverURL = ""
    @State private var saved = false
    @State private var path = NavigationPath()

    /// Sezioni che per ora restano sul sito (si aprono nel browser).
    private let siteLinks: [(String, String, String)] = [
        ("Imposta budget", "slider.horizontal.3", "/budget/imposta"), ("Ricorrenze", "repeat", "/ricorrenze"),
        ("Da rivedere", "checklist", "/da-rivedere"), ("Categorie", "square.grid.2x2", "/categorie"),
        ("Regole", "list.bullet.rectangle", "/regole"), ("Importa da Excel", "square.and.arrow.down", "/importa"),
        ("Sicurezza", "lock.shield", "/sicurezza"),
    ]

    var body: some View {
        NavigationStack(path: $path) {
            Form {
                Section("Aspetto") {
                    Picker("Tema", selection: $theme) {
                        ForEach(AppTheme.allCases) { t in Text(t.label).tag(t.rawValue) }
                    }
                    .pickerStyle(.segmented)
                }
                Section("Conti") {
                    NavigationLink(value: "bank") {
                        HStack {
                            Label("Banca", systemImage: "building.columns")
                            Spacer()
                            if let d = api.bank?.connections.first(where: { $0.mode != "enrich" })?.days_left {
                                Text("consenso: \(d) giorni")
                                    .font(.caption)
                                    .foregroundStyle(d <= 7 ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.secondary))
                            }
                        }
                    }
                }
                Section {
                    ForEach(siteLinks, id: \.2) { title, icon, path in
                        if let url = api.webURL(path) {
                            Link(destination: url) {
                                HStack {
                                    Label(title, systemImage: icon)
                                    Spacer()
                                    Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                } header: {
                    Text("Sul sito")
                } footer: {
                    Text("Queste sezioni si aprono nel browser: non sono ancora nell'app.")
                }
                Section("Server") {
                    TextField("Indirizzo del server", text: $serverURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    Button("Salva indirizzo") {
                        api.setServerURL(serverURL)
                        saved = true
                    }
                    .disabled(serverURL == api.serverURLString)
                    if saved {
                        Text("Indirizzo salvato. Riaccedi per usare il nuovo server.")
                            .font(.caption)
                    }
                }
                Section {
                    Button("Esci", role: .destructive) {
                        Task { await api.logout() }
                        dismiss()
                    }
                }
            }
            .navigationTitle("Impostazioni")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Fine") { dismiss() }
                }
            }
            .navigationDestination(for: String.self) { _ in BankView() }
            .onAppear { serverURL = api.serverURLString }
            .task {
                await api.refreshBank()
                #if DEBUG
                if APIClient.debugEnv["TRACCIA_DEBUG_PAGE"] == "bank" { path.append("bank") }
                #endif
            }
        }
    }
}
