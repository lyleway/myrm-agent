// [INPUT] Chat messages cursor pagination route and browser takeover snapshot route through sealed client.
// [OUTPUT] Older-history loader and read-only browser takeover snapshot loader with 404 graceful collapse.
// [POS] Phase 2A chat extras extension of `AppModel`; guards every suspend result by host and chat identity.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadOlderMessages() async {
        guard !isLoadingOlderMessages,
              historyHasMore,
              let cursor = historyNextCursor,
              !cursor.isEmpty,
              let session = currentSession,
              session.isActive,
              let chatID = activeChatID
        else { return }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = localized("chat.error_banner")
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        isLoadingOlderMessages = true
        defer {
            if isCurrentSession(session), activeChatID == chatID {
                isLoadingOlderMessages = false
            }
        }
        let encodedChat = SealedHTTPClient.encodePathComponent(chatID)
        let encodedCursor = Self.encodeQueryComponent(cursor)
        let target = "/api/v1/chats/\(encodedChat)/messages?before=\(encodedCursor)&limit=50"
        do {
            let response = try await session.http.send(method: "GET", target: target)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            guard response.isSuccess else {
                throw SealedClientError.requestFailed(status: response.status, body: response.body)
            }
            let envelope = try response.decodeJSON(ChatMessagesEnvelope.self)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            let older = envelope.data.displayLines.map { ChatLine($0) }
            chatLines = older + chatLines
            historyHasMore = envelope.data.hasMore
            historyNextCursor = envelope.data.nextCursor
        } catch {
            guard isCurrentSession(session), activeChatID == chatID, !Task.isCancelled else { return }
            errorMessage = localized("chat.error_banner")
        }
    }

    func loadTakeoverSnapshot(chatID: String) async {
        guard let session = currentSession, session.isActive, activeChatID == chatID else { return }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            takeoverSnapshotError = localized("chat.error_banner")
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        takeoverSnapshotLoading = true
        takeoverSnapshotError = nil
        defer {
            if isCurrentSession(session), activeChatID == chatID {
                takeoverSnapshotLoading = false
            }
        }
        let target = "/api/v1/remote-access/mobile/takeover/\(SealedHTTPClient.encodePathComponent(chatID))/snapshot"
        do {
            let response = try await session.http.send(method: "GET", target: target)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            if response.status == 404 {
                takeoverSnapshot = nil
                takeoverSnapshotUnavailable = true
                return
            }
            guard response.isSuccess else {
                throw SealedClientError.requestFailed(status: response.status, body: response.body)
            }
            let envelope = try response.decodeJSON(TakeoverSnapshotEnvelope.self)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            takeoverSnapshot = envelope.data
            takeoverSnapshotUnavailable = false
        } catch {
            guard isCurrentSession(session), activeChatID == chatID, !Task.isCancelled else { return }
            takeoverSnapshot = nil
            takeoverSnapshotUnavailable = true
            takeoverSnapshotError = localized("chat.error_banner")
        }
    }

    private static func encodeQueryComponent(_ value: String) -> String {
        var allowed = CharacterSet.urlQueryAllowed
        allowed.remove(charactersIn: "&=+?#%")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }
}
