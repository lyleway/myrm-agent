// [INPUT] SwiftUI app lifecycle, `AppModel` and notification action categories.
// [OUTPUT] `MyrmMobileApp` @main entry registering review-only notification categories.
// [POS] App entry point; all five surfaces live in RootView tabs and share one AppModel.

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
            RootView()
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
