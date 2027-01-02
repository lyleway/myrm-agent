// [INPUT] `PairingLinkPreview` parsed safely and confirm/cancel callbacks.
// [OUTPUT] `PairingConfirmationView` showing device origin, channel and safety code only.
// [POS] Incoming pairing URL confirmation sheet; never displays or persists the raw pairing link.

import MyrmMobileKit
import SwiftUI

struct PairingConfirmationView: View {
    let preview: PairingLinkPreview
    let language: AppLanguage
    let isBusy: Bool
    let onConfirm: () -> Void
    let onCancel: () -> Void
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 10) {
                        row(title: L10n.text("pairing.host_label", language: language), value: preview.displayName)
                        row(title: L10n.text("pairing.origin_label", language: language), value: preview.origin)
                        row(title: L10n.text("pairing.channel_label", language: language), value: channelDisplayName)
                    }
                    .padding(16)
                    .background(palette.card)
                    .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    VStack(alignment: .leading, spacing: 8) {
                        Text(L10n.text("pairing.safety_code_label", language: language))
                            .font(.caption)
                            .foregroundStyle(palette.mutedForeground)
                        Text(preview.publicKeyFingerprint)
                            .font(.system(.footnote, design: .monospaced))
                            .foregroundStyle(palette.foreground)
                            .textSelection(.enabled)
                        Text(L10n.text("settings.privacy_note", language: language))
                            .font(.caption)
                            .foregroundStyle(palette.mutedForeground)
                    }
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(palette.card)
                    .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    Button(action: onConfirm) {
                        HStack {
                            Spacer()
                            if isBusy {
                                ProgressView().tint(palette.accentWarmForeground)
                            } else {
                                Text(L10n.text("common.confirm", language: language))
                                    .font(.system(size: 15, weight: .semibold))
                            }
                            Spacer()
                        }
                        .padding(.vertical, 14)
                        .background(palette.accentWarm)
                        .foregroundStyle(palette.accentWarmForeground)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                    }
                    .disabled(isBusy)

                    Button(L10n.text("common.cancel", language: language), role: .cancel, action: onCancel)
                        .frame(maxWidth: .infinity)
                        .foregroundStyle(palette.mutedForeground)
                }
                .padding(20)
            }
            .background(palette.background)
            .navigationTitle(L10n.text("pairing.confirm_title", language: language))
            .navigationBarTitleDisplayMode(.inline)
        }
    }

    private var channelDisplayName: String {
        switch preview.channelCode {
        case "lan":
            return L10n.text("pairing.channel_lan", language: language)
        case "tailscale":
            return L10n.text("pairing.channel_tailscale", language: language)
        case "selfHostedRelay":
            return L10n.text("pairing.channel_self_hosted_relay", language: language)
        default:
            return L10n.text("pairing.channel_public_tunnel", language: language)
        }
    }

    private func row(title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption)
                .foregroundStyle(palette.mutedForeground)
            Text(value)
                .font(.subheadline)
                .foregroundStyle(palette.foreground)
        }
    }
}
