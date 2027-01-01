// [INPUT] Desktop `/api/v1/tasks` and `/api/v1/cron/` list endpoints through the sealed client.
// [OUTPUT] Task and Cron job list loading with per-surface error reporting.
// [POS] Tasks/plans/Cron extension of `AppModel`; read-only surface that degrades gracefully when the token disallows it.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadTasksAndCron() async {
        guard let session = currentSession, session.isActive else { return }
        tasksLoading = true
        defer { tasksLoading = false }
        var errors: [String] = []

        do {
            let taskResponse = try await session.http.send(
                method: "GET",
                target: "/api/v1/tasks?limit=20"
            )
            guard taskResponse.isSuccess else {
                throw SealedClientError.requestFailed(status: taskResponse.status, body: taskResponse.body)
            }
            tasks = try taskResponse.decodeJSON(TaskListResponse.self).tasks
        } catch {
            tasks = []
            errors.append("Tasks unavailable: \(Self.describe(error))")
        }

        do {
            let cronResponse = try await session.http.send(
                method: "GET",
                target: "/api/v1/cron/"
            )
            guard cronResponse.isSuccess else {
                throw SealedClientError.requestFailed(status: cronResponse.status, body: cronResponse.body)
            }
            cronJobs = try cronResponse.decodeJSON(CronJobsResponse.self).items
        } catch {
            cronJobs = []
            errors.append("Cron unavailable: \(Self.describe(error))")
        }

        tasksError = errors.isEmpty ? nil : errors.joined(separator: "\n")
    }
}
