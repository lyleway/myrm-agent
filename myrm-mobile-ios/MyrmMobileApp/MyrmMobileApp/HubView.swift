// [INPUT] `AppModel` hub sessions, active host projects and spawn options.
// [OUTPUT] `HubView` listing active/recent sessions and spawning a chat with registered projects.
// [POS] Hub surface; project choices consume only `RegisteredProject` id/name pairs.

import SwiftUI
import MyrmMobileKit

struct HubView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            Group {
                if model.currentSession == nil {
                    HostRequiredView(
                        title: "No active host",
                        message: "Pair a desktop from Settings to see its mobile session hub."
                    )
                } else {
                    hubList
                }
            }
            .navigationTitle("Hub")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Refresh") {
                        Task { await model.loadHub() }
                    }
                    .disabled(model.hubLoading)
                }
            }
        }
    }

    private var hubList: some View {
        List {
            if let sessions = model.hubSessions {
                Section("Active sessions") {
                    if sessions.activeSessions.isEmpty {
                        Text("No active sessions")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(sessions.activeSessions, id: \.chatId) { session in
                            Button {
                                Task { await model.openExistingChat(session.chatId) }
                            } label: {
                                activeSessionRow(session)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                Section("Recent sessions") {
                    if sessions.recentSessions.isEmpty {
                        Text("No recent sessions")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(sessions.recentSessions, id: \.chatId) { session in
                            Button {
                                Task { await model.openExistingChat(session.chatId) }
                            } label: {
                                recentSessionRow(session)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                Section("Host capacity") {
                    LabeledRow(title: "Active", value: "\(sessions.activeSessions.count) / \(sessions.maxConcurrent)")
                    LabeledRow(title: "Available slots", value: "\(sessions.availableSlots)")
                    if sessions.curtainAvailable {
                        LabeledRow(title: "Curtain", value: sessions.curtainActive ? "Active" : "Available")
                    }
                }
            } else if model.hubLoading {
                Section {
                    ProgressView("Loading sessions…")
                }
            } else {
                Section {
                    Text("Pull to refresh the mobile hub.")
                        .foregroundStyle(.secondary)
                }
            }

            spawnSection
        }
        .refreshable {
            await model.loadHub()
            await model.loadSpawnOptions()
        }
    }

    private func activeSessionRow(_ session: ActiveSessionDto) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(session.agentName ?? session.agentType)
                    .font(.headline)
                Spacer()
                Text("\(Int(session.elapsedSeconds))s")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Text(session.chatId)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .contentShape(Rectangle())
        .padding(.vertical, 2)
    }

    private func recentSessionRow(_ session: RecentSessionDto) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(session.title ?? session.chatId)
                .font(.body)
            HStack {
                if let agentName = session.agentName {
                    Text(agentName)
                }
                Spacer()
                Text(session.updatedAt)
                    .lineLimit(1)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .contentShape(Rectangle())
        .padding(.vertical, 2)
    }

    private var spawnSection: some View {
        Section("New session") {
            if let agents = model.spawnOptions?.agents, !agents.isEmpty {
                Picker("Agent", selection: $model.spawnAgentID) {
                    ForEach(agents) { agent in
                        Text(agent.name).tag(agent.id)
                    }
                }
            } else {
                TextField("Agent id", text: $model.spawnAgentID)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            }

            if model.activeHostProjects.isEmpty {
                Text("No registered projects on this host.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else {
                Picker("Project", selection: $model.spawnProjectID) {
                    Text("No project").tag("")
                    ForEach(model.activeHostProjects) { project in
                        Text(project.name).tag(project.id)
                    }
                }
            }

            TextField("Initial message", text: $model.spawnMessage, axis: .vertical)
                .lineLimit(2...5)

            Button {
                Task { await model.spawnSession() }
            } label: {
                if model.isBusy {
                    ProgressView()
                } else {
                    Text("Start session")
                }
            }
            .disabled(model.isBusy || model.spawnMessage.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }
}

struct LabeledRow: View {
    let title: String
    let value: String

    var body: some View {
        HStack {
            Text(title)
            Spacer()
            Text(value)
                .foregroundStyle(.secondary)
        }
    }
}
