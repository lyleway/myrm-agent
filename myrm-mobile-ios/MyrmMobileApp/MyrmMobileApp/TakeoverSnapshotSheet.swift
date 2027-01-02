// [INPUT] `AppModel` takeover snapshot state loaded via the chat control token and E2EE route.
// [OUTPUT] `TakeoverSnapshotSheet` read-only browser snapshot preview with manual refresh and 404 empty state.
// [POS] Chat toolbar sheet; 404 collapses to an empty state without surfacing an error banner.

import SwiftUI
import UIKit

struct TakeoverSnapshotSheet: View {
    let chatID: String
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    init(chatID: String) {
        self.chatID = chatID
    }

    var body: some View {
        NavigationStack {
            Group {
                if model.takeoverSnapshotLoading {
                    ProgressView("Capturing browser snapshot…")
                } else if let snapshot = model.takeoverSnapshot, let imageData = snapshot.imageData,
                          let image = UIImage(data: imageData) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 10) {
                            if let title = snapshot.pageTitle, !title.isEmpty {
                                Text(title)
                                    .font(.headline)
                            }
                            if let url = snapshot.pageURL, !url.isEmpty {
                                Text(url)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .textSelection(.enabled)
                            }
                            Image(uiImage: image)
                                .resizable()
                                .scaledToFit()
                                .frame(maxWidth: .infinity)
                                .clipShape(RoundedRectangle(cornerRadius: 10))
                                .accessibilityLabel("Browser snapshot preview")
                            Text("Read-only snapshot. Refresh after handling a login, 2FA or verification prompt on the host.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        .padding()
                    }
                } else if model.takeoverSnapshotUnavailable, model.takeoverSnapshotError == nil {
                    ContentUnavailableView {
                        Label("No browser preview", systemImage: "rectangle.dashed")
                    } description: {
                        Text("This chat has no active browser snapshot right now.")
                    }
                } else if let error = model.takeoverSnapshotError {
                    ContentUnavailableView {
                        Label("Snapshot unavailable", systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(error)
                    }
                } else {
                    ContentUnavailableView {
                        Label("No browser snapshot yet", systemImage: "rectangle.dashed")
                    } description: {
                        Text("Tap Refresh to capture the current browser view.")
                    }
                }
            }
            .navigationTitle("Browser preview")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button("Refresh") {
                        Task { await model.loadTakeoverSnapshot(chatID: chatID) }
                    }
                    .disabled(model.takeoverSnapshotLoading)
                }
            }
            .task {
                await model.loadTakeoverSnapshot(chatID: chatID)
            }
        }
    }
}
