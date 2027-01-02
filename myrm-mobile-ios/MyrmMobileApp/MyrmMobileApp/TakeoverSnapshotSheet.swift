// [INPUT] `AppModel` takeover snapshot state loaded on demand for the active chat.
// [OUTPUT] `TakeoverSnapshotSheet` read-only live browser preview with manual refresh and 404 empty state.
// [POS] Chat header sheet; 404 collapses cleanly to an empty state without showing an error banner.

import SwiftUI
import UIKit

struct TakeoverSnapshotSheet: View {
    let chatID: String
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.myrmPalette) private var palette

    init(chatID: String) {
        self.chatID = chatID
    }

    var body: some View {
        NavigationStack {
            Group {
                if model.takeoverSnapshotLoading {
                    ProgressView(model.localized("common.loading"))
                } else if let snapshot = model.takeoverSnapshot,
                          let imageData = snapshot.imageData,
                          let image = UIImage(data: imageData) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 10) {
                            if let title = snapshot.pageTitle, !title.isEmpty {
                                Text(title)
                                    .font(.headline)
                                    .foregroundStyle(palette.foreground)
                            }
                            if let url = snapshot.pageURL, !url.isEmpty {
                                Text(url)
                                    .font(.caption)
                                    .foregroundStyle(palette.mutedForeground)
                                    .textSelection(.enabled)
                            }
                            Image(uiImage: image)
                                .resizable()
                                .scaledToFit()
                                .frame(maxWidth: .infinity)
                                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                                .accessibilityLabel(model.localized("chat.takeover_title"))
                        }
                        .padding()
                    }
                } else {
                    VStack(spacing: 10) {
                        Image(systemName: "rectangle.dashed")
                            .font(.system(size: 32))
                            .foregroundStyle(palette.mutedForeground)
                        Text(model.localized("chat.takeover_empty"))
                            .font(.subheadline)
                            .foregroundStyle(palette.mutedForeground)
                            .multilineTextAlignment(.center)
                    }
                    .padding(32)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(palette.background)
            .navigationTitle(model.localized("chat.takeover_title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.localized("common.done")) { dismiss() }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button(model.localized("common.refresh")) {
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
