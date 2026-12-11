import LocalAuthentication
import SwiftUI

/// Traccia — app iOS nativa (MVP 1: Panoramica, Movimenti, Contanti).
/// iOS 26, SwiftUI + Liquid Glass. Niente WebView: ogni schermata parla
/// con l'API JSON v1 del server (vedi docs/api-v1.md).
@main
struct TracciaApp: App {
    @StateObject private var api: APIClient
    /// Ponte con l'Apple Watch: attivo dall'avvio, così l'orologio può chiedere dati anche con l'app in sottofondo.
    @StateObject private var watch: WatchBridge

    init() {
        let client = APIClient()
        _api = StateObject(wrappedValue: client)
        _watch = StateObject(wrappedValue: WatchBridge(api: client))
    }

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
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage("theme") private var theme = AppTheme.system.rawValue
    @AppStorage("faceIDLock") private var lockEnabled = true
    @StateObject private var lock = AppLock()
    @State private var wasInBackground = false

    var body: some View {
        ZStack {
            Group {
                switch api.authState {
                case .authenticated:
                    MainTabs()
                case .checking:
                    StartupView(message: nil)
                case .unreachable(let message):
                    StartupView(message: message)
                default:
                    LoginView()
                }
            }
            // Blocco all'apertura: i dati restano coperti finché non ti riconosce (e nell'elenco delle app aperte).
            if api.isAuthenticated && lockEnabled && (lock.locked || scenePhase != .active) {
                LockView(lock: lock)
                    .transition(.opacity)
            }
        }
        .tint(Color("AccentColor"))
        .preferredColorScheme((AppTheme(rawValue: theme) ?? .system).scheme)
        .onChange(of: scenePhase) { _, phase in
            guard lockEnabled, api.isAuthenticated else { return }
            if phase == .background {
                lock.lockNow()
                wasInBackground = true
            }
            // si chiede il volto solo tornando dallo sfondo: non a ogni riattivazione (es. dopo la richiesta stessa)
            if phase == .active && wasInBackground {
                wasInBackground = false
                Task { await lock.unlock() }
            }
        }
        .onChange(of: api.isAuthenticated) { _, authenticated in
            guard authenticated, lockEnabled else { return }
            if api.justLoggedIn {
                // accesso appena fatto con password e codice: non serve chiedere anche il volto
                api.justLoggedIn = false
                lock.locked = false
            } else {
                // sessione ancora valida dall'ultima volta: all'apertura si chiede il volto
                Task { await lock.unlock() }
            }
        }
    }
}

/// Blocco dell'app con Face ID (o Touch ID / codice del telefono se il volto non viene riconosciuto).
/// È un blocco locale in più: la sessione sul server resta quella di sempre (password + codice, 30 giorni).
@MainActor
final class AppLock: ObservableObject {
    @Published var locked = true
    @Published var failed = false
    private var asking = false

    init() {
        #if DEBUG
        // prove nel simulatore: niente blocco, a meno che non lo si voglia vedere
        // (TRACCIA_DEBUG_LOCK=1: solo la schermata; =real: comportamento vero, con la biometria del simulatore)
        if APIClient.debugEnv["TRACCIA_DEBUG_SERVER"] != nil { locked = APIClient.debugEnv["TRACCIA_DEBUG_LOCK"] != nil }
        #endif
    }

    func lockNow() {
        #if DEBUG
        if APIClient.debugEnv["TRACCIA_DEBUG_SERVER"] != nil, APIClient.debugEnv["TRACCIA_DEBUG_LOCK"] != "real" { return }
        #endif
        locked = true
        failed = false
    }

    func unlock() async {
        guard locked, !asking else { return }
        #if DEBUG
        if APIClient.debugEnv["TRACCIA_DEBUG_LOCK"] == "1" { return }
        #endif
        asking = true
        defer { asking = false }
        let context = LAContext()
        var error: NSError?
        // senza volto né codice sul telefono non c'è modo di sbloccare: in quel caso l'app non si blocca
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            locked = false
            return
        }
        do {
            let ok = try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Sblocca traccia")
            locked = !ok
            failed = !ok
        } catch {
            failed = true
        }
    }
}

/// Schermata di avvio: mentre l'app verifica la sessione (niente campo password se non serve),
/// oppure quando il server non risponde.
struct StartupView: View {
    @EnvironmentObject private var api: APIClient
    let message: String?

    var body: some View {
        ZStack {
            TracciaBackground()
            VStack(spacing: 16) {
                Image("Logo").resizable().scaledToFit().frame(width: 76, height: 76)
                    .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
                Text("traccia").font(.largeTitle.bold())
                if let message {
                    Text("Non riesco a raggiungere il server.")
                        .font(.callout)
                    Text(message)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 32)
                    Button("Riprova") { Task { await api.refreshSession() } }
                        .buttonStyle(.glassProminent)
                    Button("Cambia server o accedi di nuovo") { api.authState = .loggedOut }
                        .font(.footnote)
                    Text("Server: \(api.serverURLString)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    ProgressView()
                }
            }
        }
    }
}

struct LockView: View {
    @ObservedObject var lock: AppLock

    var body: some View {
        ZStack {
            TracciaBackground()
            VStack(spacing: 16) {
                Image("Logo").resizable().scaledToFit().frame(width: 76, height: 76)
                    .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
                Text("traccia").font(.largeTitle.bold())
                if lock.locked {
                    Button {
                        Task { await lock.unlock() }
                    } label: {
                        Label("Sblocca con Face ID", systemImage: "faceid")
                    }
                    .buttonStyle(.glassProminent)
                    if lock.failed {
                        Text("Non ti ho riconosciuto: riprova.").font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
        }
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
            Tab("Panoramica", image: "tab-dashboard", value: 0) {
                NavigationStack { OverviewView().toolbar { chrome } }
            }
            Tab("Movimenti", image: "tab-receipt-long", value: 1) {
                NavigationStack(path: $movementsPath) { TransactionsView().toolbar { chrome } }
            }
            Tab("Contanti", image: "tab-payments", value: 2) {
                NavigationStack { CashView().toolbar { chrome } }
            }
            Tab("Budget", image: "tab-savings", value: 3) {
                NavigationStack { BudgetView().toolbar { chrome } }
            }
            Tab("Report", image: "tab-bar-chart", value: 4) {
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

/// Icona colorata delle impostazioni: stessa icona e stesso colore del sito.
private struct SettingIcon: View {
    let image: String
    let color: Color

    var body: some View {
        Image(image)
            .resizable()
            .scaledToFit()
            .frame(width: 18, height: 18)
            .foregroundStyle(.white)
            .frame(width: 30, height: 30)
            .background(color, in: .rect(cornerRadius: 8))
    }
}

/// Impostazioni, nello stesso ordine della pagina del sito su iPhone:
/// Pianificazione, Dati, Account, Aspetto, Esci (più il server, che esiste solo nell'app).
struct SettingsSheet: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    @AppStorage("theme") private var theme = AppTheme.system.rawValue
    @AppStorage("faceIDLock") private var lockEnabled = true
    @State private var serverURL = ""
    @State private var saved = false
    @State private var serverVersion: String?
    @State private var path = NavigationPath()

    private func hex(_ v: UInt32) -> Color {
        Color(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }

    private func row(_ route: ManageRoute, _ image: String, _ color: UInt32) -> some View {
        NavigationLink(value: route) {
            HStack(spacing: 12) {
                SettingIcon(image: image, color: hex(color))
                Text(route == .importFile ? "Importa" : route.title)
                Spacer()
                if route == .bank, let d = api.bank?.connections.first(where: { $0.mode != "enrich" })?.days_left {
                    Text("consenso: \(d) giorni")
                        .font(.caption)
                        .foregroundStyle(d <= 7 ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.secondary))
                }
            }
        }
    }

    var body: some View {
        NavigationStack(path: $path) {
            Form {
                Section("Pianificazione") {
                    row(.budgetSet, "ic-tune", 0x315CFF)
                    row(.recurring, "ic-event-repeat", 0x0E7C7E)
                }
                Section("Dati") {
                    row(.bank, "ic-account-balance", 0x1F2937)
                    row(.importFile, "ic-upload-file", 0x64748B)
                    row(.categories, "ic-category", 0xB45309)
                    row(.rules, "ic-rule", 0x7C3AED)
                    NavigationLink(value: ManageRoute.aiUsage) {
                        HStack(spacing: 12) {
                            Image(systemName: ManageRoute.aiUsage.icon)
                                .font(.footnote)
                                .foregroundStyle(.white)
                                .frame(width: 30, height: 30)
                                .background(hex(0x0891B2), in: .rect(cornerRadius: 8))
                            Text(ManageRoute.aiUsage.title)
                        }
                    }
                    .accessibilityIdentifier("uso-ai")
                }
                Section {
                    if let url = api.webURL("/sicurezza") {
                        Link(destination: url) {
                            HStack(spacing: 12) {
                                SettingIcon(image: "ic-shield", color: hex(0x15803D))
                                Text("Sicurezza").foregroundStyle(.primary)
                                Spacer()
                                Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    Toggle(isOn: $lockEnabled) {
                        HStack(spacing: 12) {
                            Image(systemName: "faceid")
                                .foregroundStyle(.white)
                                .frame(width: 30, height: 30)
                                .background(hex(0x315CFF), in: .rect(cornerRadius: 8))
                            Text("Blocca con Face ID")
                        }
                    }
                } header: {
                    Text("Account")
                } footer: {
                    Text("Con il blocco attivo l'app chiede il volto a ogni apertura. Password e codice dell'app di autenticazione servono solo quando la sessione scade (30 giorni con «Resta collegato»). Password, verifica in due passaggi e sessioni si gestiscono dal sito.")
                }
                Section("Aspetto") {
                    Picker("Tema", selection: $theme) {
                        ForEach([AppTheme.light, .dark, .system]) { t in Text(t.label).tag(t.rawValue) }
                    }
                    .pickerStyle(.segmented)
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
                } footer: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(AppVersion.label)
                        Text("Server: \(serverVersion ?? "versione non disponibile")")
                    }
                    .frame(maxWidth: .infinity, alignment: .center)
                    .padding(.top, 8)
                    .accessibilityIdentifier("versione")
                }
            }
            .task { serverVersion = await api.get(MetaResponse.self, "/api/v1/meta").0?.version }
            .navigationTitle("Impostazioni")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Fine") { dismiss() }
                }
            }
            .tracciaDestinations()
            .onAppear { serverURL = api.serverURLString }
            .task {
                await api.refreshBank()
                #if DEBUG
                if let r = APIClient.debugEnv["TRACCIA_DEBUG_PAGE"].flatMap(ManageRoute.init(rawValue:)) { path.append(r) }
                #endif
            }
        }
    }
}
