// [INPUT] SwiftUI app lifecycle, `AppModel` and notification action categories.
// [OUTPUT] `MyrmMobileApp` @main entry launching `RootThemeHostView` with dynamic light/dark palette injection.
// [POS] App entry point; hosts the chat-first shell and review-only notification categories.

import SwiftUI
import UserNotifications

@main
struct MyrmMobileApp: App {
    @StateObject private var model = AppModel()

    init() {
        Self.registerNotificationCategories()
    }

    var body: some Scene {
        WindowGroup {
            RootThemeHostView()
                .environmentObject(model)
                .onOpenURL { url in
                    model.handleIncomingURL(url)
                }
        }
    }

    private static func registerNotificationCategories() {
        let review = UNNotificationAction(
            identifier: "MYRM_REVIEW",
            title: "Review",
            options: [.foreground]
        )
        let approval = UNNotificationCategory(
            identifier: "MYRM_APPROVAL",
            actions: [review],
            intentIdentifiers: [],
            options: []
        )
        let general = UNNotificationCategory(
            identifier: "MYRM_GENERAL",
            actions: [],
            intentIdentifiers: [],
            options: []
        )
        UNUserNotificationCenter.current().setNotificationCategories(Set([approval, general]))
    }
}

private struct RootThemeHostView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.colorScheme) private var systemScheme

    var body: some View {
        let effectiveScheme = model.themeMode.preferredColorScheme ?? systemScheme
        RootShellView()
            .environment(\.myrmPalette, MyrmPalette.forScheme(effectiveScheme))
            .preferredColorScheme(model.themeMode.preferredColorScheme)
    }
}
