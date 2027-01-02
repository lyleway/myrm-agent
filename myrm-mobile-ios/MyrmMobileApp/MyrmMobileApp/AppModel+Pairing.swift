// [INPUT] `HostRegistry.addHostValidatingRelay`, pairing links from paste, QR scanner and incoming URLs.
// [OUTPUT] Pairing preview confirmation, direct scanned pairing and in-memory URL confirmation flows.
// [POS] Pairing actions extension of `AppModel`; raw links live only in memory and are never displayed after preview.

import Foundation
import MyrmMobileKit

extension AppModel {
    func pairHost() async {
        let link = pairingLinkInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !link.isEmpty else {
            errorMessage = "Paste a pairing link from the desktop first."
            return
        }
        await pairHost(link: link, clearInput: true)
    }

    /// QR scanner path: validates and persists the scanned host immediately.
    func pairScannedLink(_ raw: String) async {
        let link = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !link.isEmpty else {
            errorMessage = "The scanned QR code was empty."
            return
        }
        await pairHost(link: link, clearInput: false)
    }

    func handleIncomingURL(_ url: URL) {
        previewPairingLink(url.absoluteString)
    }

    func previewPairingLink(_ raw: String) {
        let link = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !link.isEmpty else {
            errorMessage = "The pairing link was empty."
            return
        }
        do {
            let preview = try PairingLinkPreview.parse(link: link)
            pendingPairingLink = link
            pendingPairingPreview = preview
            clearMessages()
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func confirmPendingPairing() async {
        guard let link = pendingPairingLink else { return }
        pendingPairingLink = nil
        pendingPairingPreview = nil
        await pairHost(link: link, clearInput: false)
    }

    func cancelPendingPairing() {
        pendingPairingLink = nil
        pendingPairingPreview = nil
    }

    private func pairHost(link: String, clearInput: Bool) async {
        isBusy = true
        defer { isBusy = false }
        do {
            let record = try await registry.addHostValidatingRelay(pairingLink: link)
            if clearInput {
                pairingLinkInput = ""
            }
            let session = try registry.selectHost(id: record.profileID)
            apply(session: session, reload: true)
            infoMessage = "Paired with \(record.displayName)."
        } catch {
            errorMessage = Self.describe(error)
        }
    }
}
