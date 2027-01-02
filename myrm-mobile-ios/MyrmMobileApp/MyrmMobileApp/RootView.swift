// [INPUT] `AppModel` published navigation state and message banners.
// [OUTPUT] `RootView` five-tab shell with a dismissible status banner.
// [POS] Top-level navigation for Hub, Chat, Approvals, Tasks and Settings.

import SwiftUI

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        TabView(selection: $model.selectedTab) {
            HubView()
                .tabItem { Label("Hub", systemImage: "square.grid.2x2") }
                .tag(AppModel.Tab.hub)
            ChatView()
                .tabItem { Label("Chat", systemImage: "bubble.left.and.bubble.right") }
                .tag(AppModel.Tab.chat)
            ApprovalsView()
                .tabItem { Label("Approvals", systemImage: "checkmark.shield") }
                .tag(AppModel.Tab.approvals)
            TasksView()
                .tabItem { Label("Tasks", systemImage: "clock.arrow.circlepath") }
                .tag(AppModel.Tab.tasks)
            SettingsView()
                .tabItem { Label("Settings", systemImage: "gearshape") }
                .tag(AppModel.Tab.settings)
        }
        .task {
            model.bootstrap()
        }
        .safeAreaInset(edge: .top, spacing: 0) {
            StatusBanner()
        }
        .sheet(item: $model.pendingPairingPreview, onDismiss: {
            model.cancelPendingPairing()
        }) { preview in
            PairingConfirmationView(
                preview: preview,
                isBusy: model.isBusy,
                onConfirm: {
                    Task { await model.confirmPendingPairing() }
                },
                onCancel: {
                    model.cancelPendingPairing()
                }
            )
        }
    }
}
