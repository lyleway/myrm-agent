// [INPUT] `AppModel` host registry state, pairing input, fingerprints and token lifecycle actions.
// [OUTPUT] `SettingsView` pairing paste field, multi-host switching/revocation, fingerprint and registered projects.
// [POS] Settings surface; pairing links are never persisted and only sanitized metadata is shown.

import SwiftUI
import MyrmMobileKit

struct SettingsView: View {
    @EnvironmentObject private var model: AppModel
    @State private var showScanner = false

    var body: some View {
        NavigationStack {
            Form {
                pairingSection
                hostsSection
                activeHostSection
                projectsSection
                aboutSection
                safetySection
            }
            .navigationTitle("Settings")
            .sheet(isPresented: $showScanner) {
                QRScannerSheet { scanned in
                    showScanner = false
                    Task { await model.pairScannedLink(scanned) }
                }
            }
        }
    }

    private var pairingSection: some View {
        Section("Pair a host") {
            TextField(
                "Paste pairing link (https://…/mobile#e2ee=…&pair=…)",
                text: $model.pairingLinkInput,
                axis: .vertical
            )
            .lineLimit(2...4)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            Button {
                Task { await model.pairHost() }
            } label: {
                if model.isBusy {
                    ProgressView()
                } else {
                    Text("Pair host")
                }
            }
            .disabled(
                model.isBusy
                    || model.pairingLinkInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            )
            Button {
                showScanner = true
            } label: {
                Label("Scan QR code", systemImage: "qrcode.viewfinder")
            }
            .disabled(model.isBusy)
            Text("The link fragment is parsed by the shared core; the pair token and desktop key are stored only in Keychain.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private var hostsSection: some View {
        Section("Paired hosts") {
            if model.hosts.isEmpty {
                Text("No paired hosts yet.")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(model.hosts) { host in
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text(host.displayName)
                                .font(.headline)
                            Spacer()
                            if host.profileID == model.activeHostID {
                                Text("Active")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.green)
                            }
                        }
                        Text(host.baseURL)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text("Channel: \(host.channelCode)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                        HStack {
                            if host.profileID != model.activeHostID {
                                Button("Switch") {
                                    model.switchHost(host.profileID)
                                }
                                .buttonStyle(.bordered)
                            }
                            Spacer()
                            Button("Revoke", role: .destructive) {
                                model.revokeHost(host.profileID)
                            }
                            .buttonStyle(.bordered)
                        }
                        .font(.footnote)
                    }
                    .padding(.vertical, 4)
                }
            }
        }
    }

    @ViewBuilder
    private var activeHostSection: some View {
        Section("Active host") {
            if let host = model.activeHost {
                LabeledRow(title: "Channel", value: host.channelCode)
                if let relayDeviceID = host.relayDeviceID {
                    LabeledRow(title: "Relay device", value: relayDeviceID)
                }
                if let fingerprint = host.publicKeyFingerprint {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Desktop public key fingerprint")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text(fingerprint)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                    }
                }
                if let expires = host.pairTokenExpiresAt {
                    LabeledRow(
                        title: "Pair token expires",
                        value: Date(timeIntervalSince1970: TimeInterval(expires))
                            .formatted(date: .abbreviated, time: .shortened)
                    )
                }
                if let claims = model.currentSession?.client.pairTokenClaims() {
                    LabeledRow(title: "Token purpose", value: claims.purpose ?? "unknown")
                    if let chatID = claims.chatId {
                        LabeledRow(title: "Bound chat", value: chatID)
                    }
                }
                Button("Refresh pair token") {
                    Task { await model.refreshPairToken() }
                }
                .disabled(model.isBusy)
            } else {
                Text("No active host.")
                    .foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private var projectsSection: some View {
        Section("Registered projects") {
            if model.activeHostProjects.isEmpty {
                Text("No registered projects on this host.")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(model.activeHostProjects) { project in
                    HStack {
                        Text(project.name)
                        Spacer()
                        Text(project.id)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Text("Only registered project ids and names are consumed; host filesystem paths never reach the phone.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private var aboutSection: some View {
        Section("About") {
            LabeledRow(title: "Version", value: appVersion)
            LabeledRow(title: "Build", value: appBuild)
            LabeledRow(title: "Release channel", value: releaseChannel)
            Text("This phone is a remote control surface only. Models run on your computer or cloud host.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private var appVersion: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "—"
    }

    private var appBuild: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String) ?? "—"
    }

    private var releaseChannel: String {
        #if DEBUG
        return "Development"
        #else
        return "Release"
        #endif
    }

    private var safetySection: some View {
        Section("Notification safety") {
            Text("Approval notifications never auto-approve. On the lock screen they require unlock and open for review.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }
}
