// [INPUT] `HostRegistry.addHostValidatingRelay`, pairing links from paste, QR scanner and incoming URLs.
// [OUTPUT] Pairing preview confirmation, direct scanned pairing and in-memory URL confirmation flows.
// [POS] Pairing actions extension of `AppModel`; raw links live only in memory and surface gentle ToC notices.

import Foundation
import MyrmMobileKit

extension AppModel {
    func pairHost() async {
        let link = pairingLinkInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !link.isEmpty else {
            errorMessage = localized("settings.pair_invalid")
            return
        }
        await pairHost(link: link, clearInput: true)
    }

    func pairScannedLink(_ raw: String) async {
        let link = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !link.isEmpty else {
            errorMessage = localized("settings.pair_invalid")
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
            errorMessage = localized("settings.pair_invalid")
            return
        }
        do {
            let preview = try PairingLinkPreview.parse(link: link)
            pendingPairingLink = link
            pendingPairingPreview = preview
            clearMessages()
        } catch {
            errorMessage = localized("settings.pair_invalid")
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
            infoMessage = localized("settings.pair_success")
        } catch {
            errorMessage = localized("settings.pair_failed")
        }
    }
}
