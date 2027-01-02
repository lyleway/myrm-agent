// [INPUT] On-demand schedule queries through the sealed client.
// [OUTPUT] Read-only schedule loading that maps remote 401/403 to a gentle restricted state.
// [POS] Schedules extension of `AppModel`; never invoked during cold start.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadTasksAndCron() async {
        guard let session = currentSession, session.isActive else { return }
        _ = session.activateHubToken()
        tasksLoading = true
        tasksRestricted = false
        tasksError = nil
        defer {
            if isCurrentSession(session) {
                tasksLoading = false
            }
        }
        do {
            let cronResponse = try await session.http.send(method: "GET", target: "/api/v1/cron/")
            guard isCurrentSession(session), !Task.isCancelled else { return }
            if cronResponse.status == 401 || cronResponse.status == 403 {
                cronJobs = []
                tasksRestricted = true
                return
            }
            guard cronResponse.isSuccess else {
                tasksError = localized("schedules.error_load")
                return
            }
            cronJobs = try cronResponse.decodeJSON(CronJobsResponse.self).items
        } catch {
            guard isCurrentSession(session), !Task.isCancelled else { return }
            tasksError = localized("schedules.error_load")
        }
    }
}
