// [INPUT] `PairingLinkPreview` parsed by the shared core and confirm/cancel callbacks.
// [OUTPUT] `PairingConfirmationView` showing origin, channel and SHA-512 fingerprint only.
// [POS] Incoming pairing URL confirmation sheet; never displays or persists the raw pairing link.

import SwiftUI
import MyrmMobileKit

struct PairingConfirmationView: View {
    let preview: PairingLinkPreview
    let isBusy: Bool
    let onConfirm: () -> Void
    let onCancel: () -> Void

    var body: some View {
        NavigationStack {
            Form {
                Section("Host") {
                    LabeledRow(title: "Name", value: preview.displayName)
                    LabeledRow(title: "Origin", value: preview.origin)
                    LabeledRow(title: "Channel", value: preview.channelLabel)
                }
                Section("Desktop public key fingerprint") {
                    Text(preview.publicKeyFingerprint)
                        .font(.system(.footnote, design: .monospaced))
                        .textSelection(.enabled)
                    Text("Compare this SHA-512 fingerprint with the desktop before confirming. The pairing link is kept in memory only until you confirm or cancel.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Section {
                    Button {
                        onConfirm()
                    } label: {
                        if isBusy {
                            ProgressView()
                        } else {
                            Text("Confirm and pair")
                        }
                    }
                    .disabled(isBusy)
                    Button("Cancel", role: .cancel) {
                        onCancel()
                    }
                }
            }
            .navigationTitle("Confirm pairing")
        }
    }
}
