// [INPUT] `AppModel` active sessions, background tasks and cron job records.
// [OUTPUT] `TasksView` showing running sessions, tasks and Cron schedules.
// [POS] Tasks/plans/Cron surface; read-only and degrades to a per-section message when unavailable.

import SwiftUI
import MyrmMobileKit

struct TasksView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            List {
                if let errorText = model.tasksError {
                    Section {
                        Text(errorText)
                            .font(.footnote)
                            .foregroundStyle(.orange)
                    }
                }

                Section("Running sessions") {
                    let active = model.hubSessions?.activeSessions ?? []
                    if active.isEmpty {
                        Text("No running sessions")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(active, id: \.chatId) { session in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(session.agentName ?? session.agentType)
                                    .font(.headline)
                                HStack {
                                    Text(session.chatId)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    Spacer()
                                    Text("\(Int(session.elapsedSeconds))s")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }

                Section("Background tasks") {
                    if model.tasksLoading {
                        ProgressView("Loading tasks…")
                    } else if model.tasks.isEmpty {
                        Text("No background tasks")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(model.tasks) { task in
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(task.taskType)
                                        .font(.headline)
                                    Spacer()
                                    Text(task.status)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                if let progress = task.progress {
                                    ProgressView(value: max(0, min(1, progress)))
                                }
                                Text(task.taskID)
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }

                Section("Cron schedules") {
                    if model.tasksLoading {
                        ProgressView("Loading schedules…")
                    } else if model.cronJobs.isEmpty {
                        Text("No Cron schedules")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(model.cronJobs) { job in
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(job.name)
                                        .font(.headline)
                                    Spacer()
                                    Text(job.status)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Text(job.schedule.summary)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            .navigationTitle("Tasks")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Refresh") {
                        Task { await model.loadTasksAndCron() }
                    }
                    .disabled(model.tasksLoading)
                }
            }
            .refreshable {
                await model.loadTasksAndCron()
            }
        }
    }
}
