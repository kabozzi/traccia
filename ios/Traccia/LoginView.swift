import SwiftUI

/// Login in due passaggi: password, poi codice 2FA (o codice di recupero).
/// La 2FA si configura la prima volta dal sito web: qui l'app lo spiega
/// invece di mostrare un QR che non può inquadrare.
struct LoginView: View {
    @EnvironmentObject private var api: APIClient
    @State private var password = ""
    @State private var code = ""
    @State private var remember = true
    @State private var showServer = false

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 20) {
                    VStack(spacing: 8) {
                        Image("Logo")                       // logo di traccia (stesso del sito)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 76, height: 76)
                            .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
                            .accessibilityHidden(true)
                        Text("traccia")
                            .font(.largeTitle.bold())
                        Text("Il tuo budget, in tasca.")
                            .foregroundStyle(.secondary)
                    }
                    .padding(.top, 40)

                    switch api.authState {
                    case .needs2FA:
                        twoFAStep
                    case .needsEnrollment(let hint):
                        GlassCard {
                            VStack(alignment: .leading, spacing: 8) {
                                Label("Serve prima la 2FA", systemImage: "key.fill")
                                    .font(.headline)
                                Text(hint)
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                                Text("Apri il sito dal Mac o da Safari, accedi e inquadra il QR code. Poi torna qui.")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                                Button("Ricomincia") {
                                    Task { await api.refreshSession() }
                                }
                                .buttonStyle(.glass)
                            }
                        }
                    default:
                        passwordStep
                    }

                    if let error = api.errorMessage {
                        ErrorBanner(message: error)
                    }

                    Button("Server: \(api.serverURLString)") { showServer = true }
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                .padding()
            }
        }
        .sheet(isPresented: $showServer) {
            ServerSheet()
                .environmentObject(api)
        }
    }

    private var passwordStep: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("Accedi")
                    .font(.headline)
                SecureField("Password", text: $password)
                    .textContentType(.password)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { submitPassword() }
                Button("Continua") { submitPassword() }
                    .buttonStyle(.glassProminent)
                    .disabled(password.isEmpty || api.isLoading)
                    .frame(maxWidth: .infinity)
                if api.isLoading { ProgressView().frame(maxWidth: .infinity) }
            }
        }
    }

    private var twoFAStep: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("Codice di verifica")
                    .font(.headline)
                Text("Inserisci il codice a 6 cifre dell'app di autenticazione.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                TextField("123456", text: $code)
                    .keyboardType(.numberPad)
                    .textContentType(.oneTimeCode)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { submitCode() }
                Toggle("Resta collegato 30 giorni", isOn: $remember)
                    .font(.callout)
                Button("Accedi") { submitCode() }
                    .buttonStyle(.glassProminent)
                    .disabled(code.count < 6 || api.isLoading)
                    .frame(maxWidth: .infinity)
                if api.isLoading { ProgressView().frame(maxWidth: .infinity) }
            }
        }
    }

    private func submitPassword() {
        Task { await api.login(password: password) }
    }

    private func submitCode() {
        Task { await api.submit2FA(code: code, remember: remember) }
    }
}

struct ServerSheet: View {
    @EnvironmentObject private var api: APIClient
    @Environment(\.dismiss) private var dismiss
    @State private var serverURL = ""

    var body: some View {
        NavigationStack {
            Form {
                TextField("Indirizzo del server", text: $serverURL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                Text("Predefinito: https://budget-zaballi.duckdns.org")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .navigationTitle("Server")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Annulla") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Salva") {
                        api.setServerURL(serverURL)
                        dismiss()
                    }
                }
            }
            .onAppear { serverURL = api.serverURLString }
        }
    }
}
