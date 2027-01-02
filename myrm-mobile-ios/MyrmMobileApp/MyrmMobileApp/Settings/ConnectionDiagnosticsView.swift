// [INPUT] Active host record, session claims and manual link troubleshooting input.
// [OUTPUT] Secondary diagnostics view exposing safety fingerprint, channel, storage and manual pairing.
// [POS] Allowlisted secondary diagnostics screen; primary UI stays free of internal engineering terms.

import MyrmMobileKit
import SwiftUI

struct ConnectionDiagnosticsView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                diagCard("Connection status") {
                    if let host = model.activeHost {
                        diagRow("Host", host.displayName)
                        diagRow("Origin", host.baseURL)
                        diagRow("Channel", host.channelCode)
                        if let relay = host.relayDeviceID, !relay.isEmpty {
                            diagRow("Relay device", relay)
                        }
                        diagRow("Safety code (SHA-512)", host.publicKeyFingerprint ?? "-", mono: true)
                        diagRow("Storage", "iOS Keychain (per-host namespace)")
                        diagRow("Projects registered", "\(host.projects.count)")
                        if let expiry = host.pairTokenExpiresAt {
                            diagRow("Token expires", Date(timeIntervalSince1970: TimeInterval(expiry)).formatted())
                        }
                    } else {
                        Text("No active host.")
                            .font(.subheadline)
                            .foregroundStyle(palette.mutedForeground)
                    }
                }

                if model.activeHost != nil {
                    HStack(spacing: 10) {
                        Button("Refresh connection") {
                            Task { await model.refreshPairToken() }
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 10)
                        .background(palette.card)
                        .foregroundStyle(palette.foreground)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md))
                        .overlay(RoundedRectangle(cornerRadius: MyrmRadii.md).stroke(palette.border, lineWidth: 1))
                        .disabled(model.isBusy)

                        Button(model.localized("settings.disconnect"), role: .destructive) {
                            if let id = model.activeHostID {
                                model.revokeHost(id)
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 10)
                        .background(palette.card)
                        .foregroundStyle(palette.destructiveText)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md))
                        .overlay(RoundedRectangle(cornerRadius: MyrmRadii.md).stroke(palette.border, lineWidth: 1))
                    }
                }

                diagCard("Manual pairing link") {
                    TextField("https://…/mobile#e2ee=…&pair=…", text: $model.pairingLinkInput, axis: .vertical)
                        .lineLimit(2...4)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .font(.system(size: 12, design: .monospaced))
                        .padding(10)
                        .background(palette.secondary)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.sm))

                    Button("Pair with link") {
                        Task { await model.pairHost() }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(palette.accentWarm)
                    .foregroundStyle(palette.accentWarmForeground)
                    .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md))
                    .disabled(model.pairingLinkInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isBusy)
                }

                diagCard("Shared core notes") {
                    Text("Links are parsed by the shared core and stored in Keychain only. This screen is intended for troubleshooting.")
                        .font(.caption)
                        .foregroundStyle(palette.mutedForeground)
                }
            }
            .padding(20)
        }
        .background(palette.background)
        .navigationTitle(model.localized("settings.diagnostics"))
        .navigationBarTitleDisplayMode(.inline)
    }

    private func diagCard<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.caption.weight(.medium))
                .foregroundStyle(palette.mutedForeground)
            VStack(alignment: .leading, spacing: 8, content: content)
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(palette.card)
                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
        }
    }

    private func diagRow(_ label: String, _ value: String, mono: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.caption2)
                .foregroundStyle(palette.mutedForeground)
            Text(value)
                .font(mono ? .system(size: 12, design: .monospaced) : .system(size: 13))
                .foregroundStyle(palette.foreground)
                .textSelection(.enabled)
        }
    }
}
