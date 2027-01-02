// [INPUT] Desktop `/api/v1/tasks` and `/api/v1/cron/` list endpoints through the sealed client.
// [OUTPUT] Task and Cron job list loading with per-surface error reporting and host-identity guards.
// [POS] Tasks/plans/Cron extension of `AppModel`; read-only surface that degrades gracefully when the token disallows it.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadTasksAndCron() async {
        guard let session = currentSession, session.isActive else { return }
        _ = session.activateHubToken()
        tasksLoading = true
        defer {
            if isCurrentSession(session) {
                tasksLoading = false
            }
        }
        var loadedTasks: [TaskRecord] = []
        var loadedCron: [CronJobRecord] = []
        var errors: [String] = []

        do {
            let taskResponse = try await session.http.send(
                method: "GET",
                target: "/api/v1/tasks?limit=20"
            )
            guard isCurrentSession(session), !Task.isCancelled else { return }
            guard taskResponse.isSuccess else {
                throw SealedClientError.requestFailed(status: taskResponse.status, body: taskResponse.body)
            }
            loadedTasks = try taskResponse.decodeJSON(TaskListResponse.self).tasks
        } catch {
            guard isCurrentSession(session), !Task.isCancelled else { return }
            errors.append("Tasks unavailable: \(Self.describe(error))")
        }

        do {
            let cronResponse = try await session.http.send(
                method: "GET",
                target: "/api/v1/cron/"
            )
            guard isCurrentSession(session), !Task.isCancelled else { return }
            guard cronResponse.isSuccess else {
                throw SealedClientError.requestFailed(status: cronResponse.status, body: cronResponse.body)
            }
            loadedCron = try cronResponse.decodeJSON(CronJobsResponse.self).items
        } catch {
            guard isCurrentSession(session), !Task.isCancelled else { return }
            errors.append("Cron unavailable: \(Self.describe(error))")
        }

        guard isCurrentSession(session), !Task.isCancelled else { return }
        tasks = loadedTasks
        cronJobs = loadedCron
        tasksError = errors.isEmpty ? nil : errors.joined(separator: "\n")
    }
}
