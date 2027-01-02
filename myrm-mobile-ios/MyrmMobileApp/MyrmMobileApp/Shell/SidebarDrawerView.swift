// [INPUT] Active host, approval counts, active/recent sessions and navigation callbacks.
// [OUTPUT] Restrained 4-block sidebar drawer matching desktop mental model and low noise density.
// [POS] Primary navigation drawer for both phone slide-over and iPad split column.

import MyrmMobileKit
import SwiftUI

struct SidebarDrawerView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.myrmPalette) private var palette
    let onSelectChat: (String) -> Void
    let onNewChat: () -> Void
    let onOpenPending: () -> Void
    let onOpenSchedules: () -> Void
    let onOpenSettings: () -> Void

    private var pendingMobileCount: Int {
        model.pendingApprovals.reduce(0) { $0 + $1.items.count } + model.externalApprovals.count
    }

    private var totalNeedsYou: Int {
        pendingMobileCount + model.desktopOnlyApprovals
    }

    private var activeSessions: [ActiveSessionDto] {
        model.hubSessions?.activeSessions ?? []
    }

    private var recentSessions: [RecentSessionDto] {
        let activeIDs = Set(activeSessions.map(\.chatId))
        return (model.hubSessions?.recentSessions ?? []).filter { !activeIDs.contains($0.chatId) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            devicePill
            if totalNeedsYou > 0 {
                needsYouCard
            }
            sessionList
            Rectangle().fill(palette.border).frame(height: 1)
            footerEntries
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(palette.background.ignoresSafeArea())
    }

    private var devicePill: some View {
        Button(action: onOpenSettings) {
            HStack(spacing: 10) {
                Circle()
                    .fill(model.activeHost != nil ? palette.primary : palette.warning)
                    .frame(width: 9, height: 9)
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.activeHost?.displayName ?? model.localized("app.name"))
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(palette.foreground)
                        .lineLimit(1)
                    Text(model.localized(model.activeHost != nil ? "common.online" : "common.offline"))
                        .font(.system(size: 12))
                        .foregroundStyle(palette.mutedForeground)
                }
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.mutedForeground)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(palette.card)
            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                    .stroke(palette.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    private var needsYouCard: some View {
        Button(action: onOpenPending) {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    HStack(spacing: 6) {
                        Image(systemName: "checkmark.shield")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(palette.accentWarm)
                        Text(model.localized("drawer.needs_you"))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.foreground)
                    }
                    Spacer()
                    Text("\(totalNeedsYou)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(palette.accentWarmForeground)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(palette.accentWarm, in: Capsule())
                }
                // Reserved slot for KANBAN R4 read-only desktop-only approval hints.
                if model.desktopOnlyApprovals > 0 {
                    HStack(spacing: 6) {
                        Image(systemName: "laptopcomputer")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.mutedForeground)
                        Text("\(model.localized("drawer.desktop_only_hint")) (\(model.desktopOnlyApprovals))")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.mutedForeground)
                    }
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(palette.card)
            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                    .stroke(palette.accentWarm.opacity(0.45), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    private var sessionList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 3) {
                if !activeSessions.isEmpty {
                    sectionTitle("drawer.active_chats")
                    ForEach(activeSessions, id: \.chatId) { session in
                        let agentName = session.agentName ?? ""
                        let title = agentName.isEmpty
                            ? (session.agentType.isEmpty ? model.localized("drawer.new_chat") : session.agentType)
                            : agentName
                        let subtitleKey = ChatPresentationHelpers.sessionSubtitle(
                            isRunning: true,
                            awaitingApproval: false
                        )
                        sessionRow(
                            title: title,
                            subtitle: subtitleKey.map { model.localized($0) },
                            selected: session.chatId == model.activeChatID,
                            running: true
                        ) {
                            onSelectChat(session.chatId)
                        }
                    }
                }
                if !recentSessions.isEmpty {
                    sectionTitle("drawer.recent_chats")
                        .padding(.top, activeSessions.isEmpty ? 0 : 8)
                    ForEach(recentSessions, id: \.chatId) { session in
                        // Idle chats display a single concise title line only.
                        let rawTitle = session.title ?? ""
                        let rawAgent = session.agentName ?? ""
                        let title = rawTitle.isEmpty
                            ? (rawAgent.isEmpty ? model.localized("drawer.new_chat") : rawAgent)
                            : rawTitle
                        sessionRow(
                            title: title,
                            subtitle: nil,
                            selected: session.chatId == model.activeChatID,
                            running: false
                        ) {
                            onSelectChat(session.chatId)
                        }
                    }
                }
                if activeSessions.isEmpty && recentSessions.isEmpty {
                    Text(model.localized("drawer.no_chats"))
                        .font(.system(size: 13))
                        .foregroundStyle(palette.mutedForeground)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 20)
                }
            }
        }
        .frame(maxHeight: .infinity)
    }

    private func sectionTitle(_ key: String) -> some View {
        Text(model.localized(key))
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(palette.mutedForeground)
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
    }

    private func sessionRow(
        title: String,
        subtitle: String?,
        selected: Bool,
        running: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                if running {
                    Circle().fill(palette.primary).frame(width: 7, height: 7)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.system(size: 14, weight: selected ? .semibold : .regular))
                        .foregroundStyle(palette.foreground)
                        .lineLimit(1)
                    if let subtitle {
                        Text(subtitle)
                            .font(.system(size: 12))
                            .foregroundStyle(palette.primary)
                            .lineLimit(1)
                    }
                }
                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, subtitle != nil ? 9 : 10)
            .background(selected ? palette.secondary : Color.clear)
            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private var footerEntries: some View {
        VStack(alignment: .leading, spacing: 2) {
            footerRow("plus", title: "drawer.new_chat", action: onNewChat)
            footerRow("clock", title: "drawer.schedules", action: onOpenSchedules)
            footerRow("gearshape", title: "drawer.settings", action: onOpenSettings)
        }
    }

    private func footerRow(_ symbol: String, title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: symbol)
                    .font(.system(size: 15))
                    .foregroundStyle(palette.mutedForeground)
                    .frame(width: 22)
                Text(model.localized(title))
                    .font(.system(size: 14))
                    .foregroundStyle(palette.foreground)
                Spacer()
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 9)
        }
        .buttonStyle(.plain)
    }
}
