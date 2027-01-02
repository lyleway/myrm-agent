// [INPUT] On-demand schedule list, loading flag and restricted (remote 401/403) state.
// [OUTPUT] Read-only schedules sheet with gentle desktop guidance when remote tokens cannot read schedules.
// [POS] Replaces the obsolete Tasks tab; fetched only when opened.

import SwiftUI

struct SchedulesSheetView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if model.tasksLoading && model.cronJobs.isEmpty {
                        ProgressView(model.localized("common.loading"))
                            .frame(maxWidth: .infinity, alignment: .center)
                            .padding(.top, 32)
                    } else if model.tasksRestricted {
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: "laptopcomputer")
                                .font(.system(size: 18))
                                .foregroundStyle(palette.primary)
                            Text(model.localized("schedules.remote_restricted"))
                                .font(.system(size: 14))
                                .foregroundStyle(palette.foreground)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(palette.card)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                                .stroke(palette.border, lineWidth: 1)
                        )
                    } else if let error = model.tasksError {
                        Text(error)
                            .font(.system(size: 13))
                            .foregroundStyle(palette.destructiveText)
                    } else if model.cronJobs.isEmpty {
                        Text(model.localized("schedules.empty"))
                            .font(.system(size: 14))
                            .foregroundStyle(palette.mutedForeground)
                            .padding(.top, 16)
                    } else {
                        ForEach(model.cronJobs) { job in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(job.name)
                                    .font(.system(size: 15, weight: .medium))
                                    .foregroundStyle(palette.foreground)
                                Text(job.schedule.summary)
                                    .font(.system(size: 12))
                                    .foregroundStyle(palette.mutedForeground)
                            }
                            .padding(14)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(palette.card)
                            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                                    .stroke(palette.border, lineWidth: 1)
                            )
                        }
                    }
                }
                .padding(20)
            }
            .background(palette.background)
            .navigationTitle(model.localized("schedules.title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.localized("common.done")) { dismiss() }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button(model.localized("common.refresh")) {
                        Task { await model.loadTasksAndCron() }
                    }
                    .disabled(model.tasksLoading)
                }
            }
        }
    }
}
