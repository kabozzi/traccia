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

struct ContentView: View {
    @EnvironmentObject private var api: APIClient

    var body: some View {
        Group {
            if api.isAuthenticated {
                MainTabs()
            } else {
                LoginView()
            }
        }
        .tint(Color("AccentColor"))
    }
}

struct MainTabs: View {
    @EnvironmentObject private var api: APIClient
    @State private var showSettings = false

    var body: some View {
        // Ogni scheda ha la sua pila di navigazione: titolo, ingranaggio e pagine di dettaglio
        // (es. i movimenti di una categoria aperti dalla Panoramica).
        TabView {
            Tab("Panoramica", systemImage: "square.grid.2x2") {
                NavigationStack { OverviewView().toolbar { settingsButton } }
            }
            Tab("Movimenti", systemImage: "receipt") {
                NavigationStack { TransactionsView().toolbar { settingsButton } }
            }
            Tab("Contanti", systemImage: "banknote") {
                NavigationStack { CashView().toolbar { settingsButton } }
            }
        }
        .sheet(isPresented: $showSettings) {
            SettingsSheet()
                .environmentObject(api)
        }
    }
}

extension MainTabs {
    @ToolbarContentBuilder
    fileprivate var settingsButton: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Button("Impostazioni", systemImage: "gearshape") { showSettings = true }
        }
    }
}

struct SettingsSheet: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    @State private var serverURL = ""
    @State private var saved = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Server") {
                    TextField("Indirizzo del server", text: $serverURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    Text("Predefinito: https://budget-zaballi.duckdns.org — in casa, dalla stessa rete del Mac, puoi usare http://127.0.0.1:8766 solo se il Mac è acceso e l'iPhone è sulla stessa rete.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Section {
                    Button("Esci", role: .destructive) {
                        Task { await api.logout() }
                        dismiss()
                    }
                }
                if saved {
                    Text("Indirizzo salvato. Riaccedi per usare il nuovo server.")
                        .font(.caption)
                }
            }
            .navigationTitle("Impostazioni")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Chiudi") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Salva") {
                        api.setServerURL(serverURL)
                        saved = true
                    }
                }
            }
            .onAppear { serverURL = api.serverURLString }
        }
    }
}
